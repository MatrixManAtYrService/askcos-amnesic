// The forward predictor's chemistry: what upstream's WLDN5 service does with
// RDKit either side of its two networks.
//
// A module of its own, with an RDKit of its own, because this predictor is
// chemistry throughout: it reads the reactants into a graph before the
// networks, and after them writes every candidate's bond changes out as
// molecules, a hundred to a request. PLAN.md's phase 8 gives each ported
// module a worker of its own so that ending the worker gives its memory
// back, and a worker cannot share another's WASM module. The condition
// recommender borrowed its two fingerprints from the runtime's worker; a
// hundred molecules a request is not something to borrow. It also leaves
// the modules a search runs on the bytes that were measured.
//
//   wlnGraph      wln/utils.py `set_map`, and the first halves of
//                 wln/core/mol_graph.py and wln/rank/mol_graph.py
//                 `smiles2graph`: the features, and the bookkeeping the
//                 enumeration reads (`modules/forward_wldn5`'s `Graph`)
//   wlnProducts   wln/rank/utils.py `focus_mol` and
//                 wln/rank/eval_by_smiles.py `edit_mol_smiles`, for each
//                 candidate; and what template_free.py `evaluate` then asks
//                 of each molecule those wrote
//   wlnElements   wln/constants.py `ELEMENTS`, for the build to hold to
//                 upstream's
//
// **The editing is a transcription call for call, and has to be.** It works
// on a molecule whose bonds it has changed and whose valences it has not
// recomputed, and then writes that as SMILES and reads it back. What the
// SMILES says depends on which of RDKit's cached numbers are stale at each
// call: an oxygen that has just been given a second bond is still written
// as the hydroxyl it was computed as, and reading that back is what makes
// it an ether. None of that is stated anywhere in upstream's code; it is
// what the calls do in that order. So each line below is one of upstream's
// lines, in upstream's order, and where one looks redundant it is not
// removed.
//
// Everything is returned as JSON text, which is what the networks' module
// reads. A failure is thrown as a JS Error: upstream's service catches any
// exception and answers FAIL, so what failed is for a person to read and
// nothing compares it.
#include <emscripten/bind.h>
#include <emscripten/val.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <map>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include <GraphMol/ChemReactions/Reaction.h>
#include <GraphMol/ChemReactions/ReactionParser.h>
#include <GraphMol/Descriptors/MolDescriptors.h>
#include <GraphMol/GraphMol.h>
#include <GraphMol/MolOps.h>
#include <GraphMol/RingInfo.h>
#include <GraphMol/SmilesParse/SmilesParse.h>
#include <GraphMol/SmilesParse/SmilesWrite.h>
#include <RDGeneral/RDLog.h>
#include <RDGeneral/versions.h>

using emscripten::val;

namespace {

[[noreturn]] void fail(const std::string& message) {
    val::global("Error").new_(message).throw_();
    __builtin_unreachable();
}

template <typename F>
auto guarded(const char* where, F&& body) -> decltype(body()) {
    try {
        return body();
    } catch (const std::exception& e) {
        fail(std::string(where) + ": " + e.what());
    } catch (...) {
        fail(std::string(where) + ": unknown C++ exception");
    }
}

// `Chem.MolFromSmiles`: null where the Python gives None, which is both a
// SMILES that is not one and a molecule RDKit will not sanitise.
std::unique_ptr<RDKit::RWMol> parse(const std::string& smiles) {
    std::unique_ptr<RDKit::RWMol> mol;
    try {
        mol.reset(RDKit::SmilesToMol(smiles));
    } catch (...) {
        mol.reset();
    }
    return mol;
}

// Where the Python goes on to use a None and raises.
std::unique_ptr<RDKit::RWMol> must(const std::string& smiles, const char* what) {
    auto mol = parse(smiles);
    if (!mol) throw std::runtime_error(std::string(what) + " cannot be read: " + smiles);
    return mol;
}

std::vector<std::string> split(const std::string& text, char at) {
    std::vector<std::string> parts;
    std::string::size_type from = 0;
    while (true) {
        auto to = text.find(at, from);
        parts.push_back(text.substr(from, to == std::string::npos ? to : to - from));
        if (to == std::string::npos) return parts;
        from = to + 1;
    }
}

std::string jsonText(const std::string& text) {
    std::string out = "\"";
    for (char c : text) {
        if (c == '"' || c == '\\') out.push_back('\\');
        out.push_back(c);
    }
    out.push_back('"');
    return out;
}

std::string number(double value) {
    char buffer[40];
    std::snprintf(buffer, sizeof buffer, "%.17g", value);
    return buffer;
}

template <typename T>
std::string listed(const std::vector<T>& values) {
    std::string out = "[";
    for (size_t i = 0; i < values.size(); ++i) {
        if (i) out.push_back(',');
        out += number(static_cast<double>(values[i]));
    }
    out.push_back(']');
    return out;
}

// wln/constants.py
const std::vector<std::string> ELEMENTS = {
    "C",  "N",  "O",  "S",  "F",  "Si", "P",  "Cl", "Br", "Mg", "Na", "Ca", "Fe", "As", "Al", "I",
    "B",  "V",  "K",  "Tl", "Yb", "Sb", "Sn", "Ag", "Pd", "Co", "Se", "Ti", "Zn", "H",  "Li", "Ge",
    "Cu", "Au", "Ni", "Cd", "In", "Mn", "Zr", "Cr", "Pt", "Hg", "Pb", "W",  "Ru", "Nb", "Re", "Te",
    "Rh", "Tc", "Ba", "Bi", "Hf", "Mo", "U",  "Sm", "Os", "Ir", "Ce", "Gd", "Ga", "Cs", "unknown",
};
const RDKit::Bond::BondType BOND_TYPES[] = {
    RDKit::Bond::UNSPECIFIED, RDKit::Bond::SINGLE, RDKit::Bond::DOUBLE, RDKit::Bond::TRIPLE, RDKit::Bond::AROMATIC,
};

// `onek_encoding_unk`: what is not in the set counts as its last member.
template <typename T>
void oneHot(std::vector<float>& into, const T& value, const std::vector<T>& allowed) {
    auto found = std::find(allowed.begin(), allowed.end(), value);
    size_t place = found == allowed.end() ? allowed.size() - 1 : static_cast<size_t>(found - allowed.begin());
    for (size_t i = 0; i < allowed.size(); ++i) into.push_back(i == place ? 1.0f : 0.0f);
}

// `get_atom_idx`
int indexOf(const RDKit::Atom* atom) { return atom->getAtomMapNum() - 1; }

bool inRing(const RDKit::ROMol& mol, const RDKit::Bond* bond) {
    return mol.getRingInfo()->numBondRings(bond->getIdx()) != 0;
}

// `set_map`: the reactants with every atom mapped. A full set of maps is
// kept; anything less is replaced by the atoms' own order.
std::string setMap(const std::string& smiles) {
    auto first = must(smiles, "the reactants");
    auto mol = must(RDKit::MolToSmiles(*first), "the reactants, written again");
    bool ok = mol->getNumAtoms() > 0;
    if (!ok) throw std::runtime_error("no atoms");
    std::set<int> seen;
    for (auto atom : mol->atoms()) {
        int map = atom->getAtomMapNum();
        if (map == 0 || !seen.insert(map).second) ok = false;
    }
    if (ok && *seen.rbegin() > static_cast<int>(mol->getNumAtoms())) ok = false;
    if (!ok) {
        int next = 1;
        for (auto atom : mol->atoms()) atom->setAtomMapNum(next++);
    }
    return RDKit::MolToSmiles(*mol);
}

std::string wlnGraph(const std::string& input) {
    return guarded("wlnGraph", [&] {
        // `predict`: of a reaction, the reactants.
        std::string smiles = input.find('>') == std::string::npos ? input : input.substr(0, input.find('>'));
        const std::string mapped = setMap(smiles);
        auto mol = must(mapped, "the mapped reactants");
        const int atoms = static_cast<int>(mol->getNumAtoms());
        const int bonds = static_cast<int>(mol->getNumBonds());

        const std::vector<int> degrees = {0, 1, 2, 3, 4, 5};
        const std::vector<int> explicits = {1, 2, 3, 4, 5, 6};
        const std::vector<int> implicits = {0, 1, 2, 3, 4, 5};
        const std::vector<int> charges = {-3, -2, -1, 0, 1, 2, 3};

        std::vector<std::vector<float>> coreAtoms(atoms), rankAtoms(atoms);
        std::vector<double> free(atoms, 0.0);
        std::vector<int> flags(atoms, 0), component(atoms, 0);
        for (auto atom : mol->atoms()) {
            int idx = indexOf(atom);
            if (idx < 0 || idx >= atoms) throw std::runtime_error("an atom's map is not one of the atoms");
            const std::string symbol = atom->getSymbol();
            const int degree = static_cast<int>(atom->getDegree());
            const int explicitValence = atom->getExplicitValence();
            const int implicitValence = atom->getImplicitValence();
            const float aromatic = atom->getIsAromatic() ? 1.0f : 0.0f;

            auto& core = coreAtoms[idx];
            oneHot(core, symbol, ELEMENTS);
            oneHot(core, degree, degrees);
            oneHot(core, explicitValence, explicits);
            oneHot(core, implicitValence, implicits);
            core.push_back(aromatic);

            auto& rank = rankAtoms[idx];
            oneHot(rank, symbol, ELEMENTS);
            oneHot(rank, atom->getFormalCharge(), charges);
            oneHot(rank, degree, degrees);
            oneHot(rank, explicitValence, explicits);
            oneHot(rank, implicitValence, implicits);
            rank.push_back(aromatic);

            free[idx] += static_cast<double>(atom->getTotalNumHs()) + std::abs(atom->getFormalCharge());
            const int z = atom->getAtomicNum();
            if (z == 6) {
                flags[idx] |= 1;
                if (atom->getIsAromatic()) {
                    RDKit::ROMol::ADJ_ITER nbr, end;
                    for (boost::tie(nbr, end) = mol->getAtomNeighbors(atom); nbr != end; ++nbr) {
                        const RDKit::Atom* other = mol->getAtomWithIdx(*nbr);
                        if (other->getAtomicNum() == 7 && other->getDegree() == 2) {
                            flags[idx] |= 2;
                            break;
                        }
                    }
                }
            } else if (z == 7) {
                free[idx] += 1 - atom->getFormalCharge();
                flags[idx] |= 4;
            } else if (z == 15) {
                free[idx] += 1 - atom->getFormalCharge();
                flags[idx] |= 8;
            } else if (z == 8) {
                flags[idx] |= 32;
            } else if (z == 16) {
                flags[idx] |= 16;
            }
        }

        const int rows = std::max(bonds, 1);
        std::vector<float> coreBonds(rows * 6, 0.0f), rankBonds(rows * 5, 0.0f);
        std::vector<int> ends, kinds, rings;
        for (auto bond : mol->bonds()) {
            const int idx = static_cast<int>(bond->getIdx());
            const auto type = bond->getBondType();
            const bool ring = inRing(*mol, bond);
            const float is[4] = {
                type == RDKit::Bond::SINGLE ? 1.0f : 0.0f, type == RDKit::Bond::DOUBLE ? 1.0f : 0.0f,
                type == RDKit::Bond::TRIPLE ? 1.0f : 0.0f, type == RDKit::Bond::AROMATIC ? 1.0f : 0.0f,
            };
            for (int k = 0; k < 4; ++k) coreBonds[idx * 6 + k] = rankBonds[idx * 5 + k] = is[k];
            coreBonds[idx * 6 + 4] = bond->getIsConjugated() ? 1.0f : 0.0f;
            coreBonds[idx * 6 + 5] = ring ? 1.0f : 0.0f;
            rankBonds[idx * 5 + 4] = ring ? 1.0f : 0.0f;
            ends.push_back(indexOf(bond->getBeginAtom()));
            ends.push_back(indexOf(bond->getEndAtom()));
            // `BOND_TYPES.index(...)`, which raises for a type not in it.
            int kind = -1;
            for (int k = 1; k < 5; ++k) {
                if (BOND_TYPES[k] == type) kind = k;
            }
            if (kind < 0) throw std::runtime_error("a bond that is not single, double, triple or aromatic");
            kinds.push_back(kind);
            rings.push_back(ring ? 1 : 0);
        }

        // `get_bin_feature`: which of the dot-separated molecules an atom is in.
        const auto pieces = split(mapped, '.');
        for (size_t i = 0; i < pieces.size(); ++i) {
            auto piece = must(pieces[i], "one of the reactants");
            for (auto atom : piece->atoms()) {
                int idx = indexOf(atom);
                if (idx < 0 || idx >= atoms) throw std::runtime_error("an atom's map is not one of the atoms");
                component[idx] = static_cast<int>(i);
            }
        }

        std::vector<float> flatCore, flatRank;
        for (const auto& row : coreAtoms) flatCore.insert(flatCore.end(), row.begin(), row.end());
        for (const auto& row : rankAtoms) flatRank.insert(flatRank.end(), row.begin(), row.end());

        std::string out = "{";
        out += "\"mapped\":" + jsonText(mapped);
        out += ",\"atoms\":" + std::to_string(atoms);
        out += ",\"core_atoms\":" + listed(flatCore);
        out += ",\"core_bonds\":" + listed(coreBonds);
        out += ",\"rank_atoms\":" + listed(flatRank);
        out += ",\"rank_bonds\":" + listed(rankBonds);
        out += ",\"ends\":" + listed(ends);
        out += ",\"kinds\":" + listed(kinds);
        out += ",\"rings\":" + listed(rings);
        out += ",\"free\":" + listed(free);
        out += ",\"flags\":" + listed(flags);
        out += ",\"component\":" + listed(component);
        out += ",\"components\":" + std::to_string(pieces.size());
        out += "}";
        return out;
    });
}

// eval_by_smiles.py's `clean_rxns_postsani`, in its order.
const char* const CLEAN_POSTSANI[] = {
    "[n;H1;+0:1]:[n;H0;+1:2]>>[n;H0;+0:1]:[n;H0;+0:2]",
    "[n;H1;+0:1]:[c:3]:[n;H0;+1:2]>>[n;H0;+0:1]:[*:3]:[n;H0;+0:2]",
    "[#7;H0;+:1]-[O;H1;+0:2]>>[#7;H0;+:1]-[O;H0;-:2]",
    "[C;H0;+0:1](=[O;H0;+0:2])[O;H0;-1:3]>>[C;H0;+0:1](=[O;H0;+0:2])[O;H1;+0:3]",
    "[I,Br,F;H1;D0;+0:1]>>[*;H0;-1:1]",
    "[N;H0;-1:1]([C:2])[C:3]>>[N;H1;+0:1]([*:2])[*:3]",
};

const std::vector<std::unique_ptr<RDKit::ChemicalReaction>>& cleaners() {
    static std::vector<std::unique_ptr<RDKit::ChemicalReaction>> made;
    if (made.empty()) {
        for (const char* smarts : CLEAN_POSTSANI) {
            std::unique_ptr<RDKit::ChemicalReaction> rxn(RDKit::RxnSmartsToChemicalReaction(smarts));
            if (!rxn) throw std::runtime_error(std::string("not a reaction: ") + smarts);
            rxn->initReactantMatchers();
            made.push_back(std::move(rxn));
        }
    }
    return made;
}

double bondSum(const RDKit::ROMol& mol, const RDKit::Atom* atom, int* count = nullptr) {
    double sum = 0.0;
    int n = 0;
    RDKit::ROMol::OEDGE_ITER bond, end;
    for (boost::tie(bond, end) = mol.getAtomBonds(atom); bond != end; ++bond) {
        sum += mol[*bond]->getBondTypeAsDouble();
        ++n;
    }
    if (count) *count = n;
    return sum;
}

struct Edit {
    int x, y, t;
};

// `edit_mol_smiles(rmol, edits, atommap=False)`.
//
// UPSTREAM QUIRK, and the one thing here that is not a transcription:
// upstream removes a bond and then asks the removed bond its type, twice, to
// decide two special cases (a bond lost on an aromatic nitrogen; a C=O lost
// next to an aromatic NH). The bond has been freed by then. What the
// question answers is whatever the allocator left in that memory: with
// glibc, which leaves it alone, the type the bond had, and the special cases
// run; with an allocator that zeroes what is freed (macOS since 13), no type
// at all, and they never do. `removedReadsAsItWas` says which. Upstream's
// service runs on Linux.
std::vector<std::string> editMolSmiles(const RDKit::ROMol& rmol, const std::vector<Edit>& edits,
                                       bool removedReadsAsItWas) {
    RDKit::RWMol newMol(rmol);

    // Keep track of aromatic nitrogens, might cause explicit hydrogen issues
    std::set<int> aromaticNitrogen;
    std::map<int, int> carbonylNextToNH, carbonDeg3NextToN;
    for (auto a : newMol.atoms()) {
        if (a->getIsAromatic() && a->getSymbol() == "N") {
            aromaticNitrogen.insert(static_cast<int>(a->getIdx()));
            RDKit::ROMol::ADJ_ITER nbrIdx, endNbrs;
            for (boost::tie(nbrIdx, endNbrs) = newMol.getAtomNeighbors(a); nbrIdx != endNbrs; ++nbrIdx) {
                const RDKit::Atom* nbr = newMol.getAtomWithIdx(*nbrIdx);
                bool hasDouble = false;
                RDKit::ROMol::OEDGE_ITER bond, end;
                for (boost::tie(bond, end) = newMol.getAtomBonds(nbr); bond != end; ++bond) {
                    if (newMol[*bond]->getBondTypeAsDouble() == 2.0) hasDouble = true;
                }
                if (a->getNumExplicitHs() == 1 && nbr->getSymbol() == "C" && nbr->getIsAromatic() && hasDouble) {
                    carbonylNextToNH[static_cast<int>(nbr->getIdx())] = static_cast<int>(a->getIdx());
                } else if (a->getNumExplicitHs() == 0 && nbr->getSymbol() == "C" && nbr->getIsAromatic() &&
                           nbr->getDegree() == 3) {
                    carbonDeg3NextToN[static_cast<int>(nbr->getIdx())] = static_cast<int>(a->getIdx());
                }
            }
        } else {
            a->setNumExplicitHs(0);
        }
    }
    newMol.updatePropertyCache();

    std::map<int, int> amap;
    for (auto atom : rmol.atoms()) amap[indexOf(atom)] = static_cast<int>(atom->getIdx());

    // Apply the edits as predicted
    for (const auto& edit : edits) {
        const int ax = amap.at(edit.x), ay = amap.at(edit.y);
        RDKit::Bond* bond = newMol.getBondBetweenAtoms(ax, ay);
        RDKit::Atom* a1 = newMol.getAtomWithIdx(ax);
        RDKit::Atom* a2 = newMol.getAtomWithIdx(ay);
        if (bond != nullptr) {
            const double had = removedReadsAsItWas ? bond->getBondTypeAsDouble() : 0.0;
            newMol.removeBond(ax, ay);

            // Are we losing a bond on an aromatic nitrogen?
            if (had == 1.0) {
                if (aromaticNitrogen.count(ax)) {
                    if (a1->getTotalNumHs() == 0) {
                        a1->setNumExplicitHs(1);
                    } else if (a1->getFormalCharge() == 1) {
                        a1->setFormalCharge(0);
                    }
                } else if (aromaticNitrogen.count(ay)) {
                    if (a2->getTotalNumHs() == 0) {
                        a2->setNumExplicitHs(1);
                    } else if (a2->getFormalCharge() == 1) {
                        a2->setFormalCharge(0);
                    }
                }
            }

            // Are we losing a c=O bond on an aromatic ring? If so, remove H from adjacent nH if appropriate
            if (had == 2.0) {
                if (carbonylNextToNH.count(ax)) {
                    newMol.getAtomWithIdx(carbonylNextToNH[ax])->setNumExplicitHs(0);
                } else if (carbonylNextToNH.count(ay)) {
                    newMol.getAtomWithIdx(carbonylNextToNH[ay])->setNumExplicitHs(0);
                }
            }
        }

        if (edit.t > 0) {
            newMol.addBond(ax, ay, BOND_TYPES[edit.t]);

            // Special alkylation case?
            if (edit.t == 1) {
                if (aromaticNitrogen.count(ax)) {
                    if (a1->getTotalNumHs() == 1) {
                        a1->setNumExplicitHs(0);
                    } else {
                        a1->setFormalCharge(1);
                    }
                } else if (aromaticNitrogen.count(ay)) {
                    if (a2->getTotalNumHs() == 1) {
                        a2->setNumExplicitHs(0);
                    } else {
                        a2->setFormalCharge(1);
                    }
                }
            }

            // Are we getting a c=O bond on an aromatic ring? If so, add H to adjacent nH0 if appropriate
            if (edit.t == 2) {
                if (carbonDeg3NextToN.count(ax)) {
                    newMol.getAtomWithIdx(carbonDeg3NextToN[ax])->setNumExplicitHs(1);
                } else if (carbonDeg3NextToN.count(ay)) {
                    newMol.getAtomWithIdx(carbonDeg3NextToN[ay])->setNumExplicitHs(1);
                }
            }
        }
    }

    // `new_mol.GetMol()`: a copy.
    RDKit::ROMol predMol(newMol);

    // Clear formal charges to make molecules valid
    // Note: because S and P (among others) can change valence, be more flexible
    for (auto atom : predMol.atoms()) {
        atom->setAtomMapNum(0);
        const std::string symbol = atom->getSymbol();
        const int charge = atom->getFormalCharge();
        int count = 0;
        if (symbol == "N" && charge == 1) {  // exclude negatively-charged azide
            if (bondSum(predMol, atom) <= 3) atom->setFormalCharge(0);
        } else if (symbol == "N" && charge == -1) {  // handle negatively-charged azide addition
            bool nextToN = false;
            RDKit::ROMol::ADJ_ITER nbr, end;
            for (boost::tie(nbr, end) = predMol.getAtomNeighbors(atom); nbr != end; ++nbr) {
                if (predMol.getAtomWithIdx(*nbr)->getSymbol() == "N") nextToN = true;
            }
            if (bondSum(predMol, atom) == 3 && nextToN) atom->setFormalCharge(0);
        } else if (symbol == "N") {
            if (bondSum(predMol, atom) == 4 && !atom->getIsAromatic()) atom->setFormalCharge(1);
        } else if (symbol == "C" && charge != 0) {
            atom->setFormalCharge(0);
        } else if (symbol == "O" && charge != 0) {
            if (bondSum(predMol, atom) + atom->getNumExplicitHs() == 2) atom->setFormalCharge(0);
        } else if ((symbol == "Cl" || symbol == "Br" || symbol == "I" || symbol == "F") && charge != 0) {
            if (bondSum(predMol, atom) == 1) atom->setFormalCharge(0);
        } else if (symbol == "S" && charge != 0) {
            const double sum = bondSum(predMol, atom);
            if (sum == 2 || sum == 4 || sum == 6) atom->setFormalCharge(0);
        } else if (symbol == "P") {  // quartenary phosphorous should be pos. charge with 0 H
            const double sum = bondSum(predMol, atom, &count);
            if (sum == 4 && count == 4) {
                atom->setFormalCharge(1);
                atom->setNumExplicitHs(0);
            } else if (sum == 3 && count == 3) {  // make sure neutral
                atom->setFormalCharge(0);
            }
        } else if (symbol == "B") {  // quartenary boron should be neg. charge with 0 H
            const double sum = bondSum(predMol, atom, &count);
            if (sum == 4 && count == 4) {
                atom->setFormalCharge(-1);
                atom->setNumExplicitHs(0);
            }
        } else if (symbol == "Mg" || symbol == "Zn") {
            const double sum = bondSum(predMol, atom, &count);
            if (sum == 1 && count == 1) atom->setFormalCharge(1);
        } else if (symbol == "Si") {
            const double sum = bondSum(predMol, atom, &count);
            if (sum == count) atom->setNumExplicitHs(std::max(0, 4 - count));
        }
    }

    // Bounce to/from SMILES to try to sanitize
    const std::string predSmiles = RDKit::MolToSmiles(predMol, false);
    const auto predList = split(predSmiles, '.');
    std::vector<std::unique_ptr<RDKit::ROMol>> predMols;
    for (const auto& one : predList) predMols.push_back(parse(one));

    for (size_t i = 0; i < predMols.size(); ++i) {
        // Check if we failed/succeeded in previous step
        if (!predMols[i]) continue;

        // Else, try post-sanitiztion fixes in structure
        auto mol = parse(RDKit::MolToSmiles(*predMols[i], false));
        if (!mol) continue;
        RDKit::ROMOL_SPTR reactant(new RDKit::ROMol(*mol));
        for (const auto& rxn : cleaners()) {
            RDKit::MOL_SPTR_VECT reactants{reactant};
            auto out = rxn->runReactants(reactants);
            if (out.empty()) continue;
            try {
                RDKit::RWMol product(*out[0][0]);
                RDKit::MolOps::sanitizeMol(product);
                predMols[i] = parse(RDKit::MolToSmiles(product, false));
            } catch (...) {
                // "Could not sanitize postsani reaction product": upstream
                // prints, and keeps what it had.
            }
        }
    }

    std::vector<std::string> written;
    for (const auto& mol : predMols) {
        if (mol) written.push_back(RDKit::MolToSmiles(*mol, false));
    }
    return written;
}

// `edits`: how many candidates, then for each how many bonds it changes and
// each bond as two atoms and the new bond's index into `BOND_TYPES`.
std::string wlnProducts(const std::string& mapped, val edits, bool removedReadsAsItWas) {
    return guarded("wlnProducts", [&] {
        const std::vector<int> flat = emscripten::vecFromJSArray<int>(edits);
        auto rmol = must(mapped, "the mapped reactants");

        // `focus_mol`: the reactants, one molecule at a time, each with the
        // atoms its text names.
        const auto pieces = split(RDKit::MolToSmiles(*rmol), '.');
        std::vector<std::set<int>> named(pieces.size());
        for (size_t i = 0; i < pieces.size(); ++i) {
            const std::string& piece = pieces[i];
            for (size_t at = 0; at < piece.size(); ++at) {
                if (piece[at] != ':') continue;
                size_t digit = at + 1;
                int map = 0;
                while (digit < piece.size() && piece[digit] >= '0' && piece[digit] <= '9') {
                    map = map * 10 + (piece[digit] - '0');
                    ++digit;
                }
                if (digit > at + 1) named[i].insert(map - 1);
            }
        }
        std::vector<std::string> unmapped(pieces.size());
        std::vector<bool> have(pieces.size(), false);

        std::string out = "{\"products\":[";
        std::map<std::string, std::string> fragments;
        size_t at = 0;
        if (flat.empty()) throw std::runtime_error("no candidates");
        const int candidates = flat[at++];
        for (int c = 0; c < candidates; ++c) {
            if (at >= flat.size()) throw std::runtime_error("the edits end early");
            const int count = flat[at++];
            if (at + static_cast<size_t>(count) * 3 > flat.size()) throw std::runtime_error("the edits end early");
            std::vector<Edit> list;
            std::set<int> involved;
            for (int k = 0; k < count; ++k) {
                Edit edit{flat[at], flat[at + 1], flat[at + 2]};
                at += 3;
                if (edit.t < 0 || edit.t > 4) throw std::runtime_error("not a bond type");
                involved.insert(edit.x);
                involved.insert(edit.y);
                list.push_back(edit);
            }

            std::string focused;
            std::vector<std::string> rest;
            for (size_t i = 0; i < pieces.size(); ++i) {
                bool touched = false;
                for (int atom : named[i]) {
                    if (involved.count(atom)) touched = true;
                }
                if (touched) {
                    focused += "." + pieces[i];
                } else {
                    if (!have[i]) {
                        auto piece = must(pieces[i], "one of the reactants");
                        for (auto atom : piece->atoms()) atom->setAtomMapNum(0);
                        unmapped[i] = RDKit::MolToSmiles(*piece);
                        have[i] = true;
                    }
                    rest.push_back(unmapped[i]);
                }
            }
            auto focusedMol = must(focused.empty() ? focused : focused.substr(1), "the reactants a candidate changes");
            auto products = editMolSmiles(*focusedMol, list, removedReadsAsItWas);
            products.insert(products.end(), rest.begin(), rest.end());

            if (c) out.push_back(',');
            out.push_back('[');
            for (size_t i = 0; i < products.size(); ++i) {
                if (i) out.push_back(',');
                out += jsonText(products[i]);
                // `evaluate`: each molecule as RDKit names it, and what
                // that one weighs.
                if (!fragments.count(products[i])) {
                    std::string entry = "null";
                    if (auto mol = parse(products[i])) {
                        const std::string canonical = RDKit::MolToSmiles(*mol);
                        auto again = parse(canonical);
                        entry = "[" + jsonText(canonical) + "," +
                                (again ? number(RDKit::Descriptors::calcAMW(*again)) : std::string("null")) + "]";
                    }
                    fragments[products[i]] = entry;
                }
            }
            out.push_back(']');
        }
        out += "],\"fragments\":{";
        bool first = true;
        for (const auto& [smiles, entry] : fragments) {
            if (!first) out.push_back(',');
            first = false;
            out += jsonText(smiles) + ":" + entry;
        }
        out += "}}";
        return out;
    });
}

std::string wlnElements() {
    std::string out = "[";
    for (size_t i = 0; i < ELEMENTS.size(); ++i) {
        if (i) out.push_back(',');
        out += jsonText(ELEMENTS[i]);
    }
    return out + "]";
}

std::string rdkitVersion() { return RDKit::rdkitVersion; }

}  // namespace

EMSCRIPTEN_BINDINGS(askcos_forward_chem) {
    using namespace emscripten;
    function("rdkitVersion", &rdkitVersion);
    function("wlnGraph", &wlnGraph);
    function("wlnProducts", &wlnProducts);
    function("wlnElements", &wlnElements);
}

int main() {
    // Quiet RDKit's parse warnings; callers get failures as thrown Errors.
    boost::logging::disable_logs("rdApp.*");
    return 0;
}
