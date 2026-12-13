// The atom mapper's chemistry: what RDKit does either side of RXNMapper's
// network, and what upstream's `expand_one` then does with the mapping.
//
// A module of its own, as the forward predictor's is (`forward.cpp`), so
// that the worker that holds it can be ended and so that the modules a
// search runs on stay the bytes that were measured. Four functions, in the
// order a reaction meets them:
//
//   prepare       rxnmapper `smiles_utils.process_reaction`, through
//                 rxn-chem-utils' `canonicalize_smiles`: each compound with
//                 its atom maps removed and canonicalised, each side sorted;
//                 and what `attention.AttentionScorer` then asks of RDKit,
//                 which is every atom's element and its bonds
//   write         rxnmapper `smiles_utils.generate_atom_mapped_reaction_atoms`:
//                 the reaction again, with the mapping written into it
//   outputOrder   expand_one_controller.py: the order `MolToSmiles` wrote
//                 the target's atoms in (`_smilesAtomOutputOrder`)
//   reacting      rdchiral_util.py `get_reacting_atoms`, and the
//                 controller's renumbering of both sides by that order
//
// and `respell`, which is nobody's: a mapped molecule written again, for a
// comparison to know two spellings of one by.
//
// Between `prepare` and `write` are the tokenizer, the network and the
// mapping itself, which are not chemistry: `modules/atom_map_rxnmapper` and
// an ONNX graph.
//
// The first two are the mapper service's, which pins RDKit 2020.09.5. The
// last two are `expand_one`'s, which pins 2022.09.5 and so reads the
// mapper's numbering with another release's canonical order. Here both are
// one RDKit. Where the two releases would order a product's atoms
// differently, upstream's numbers are of another molecule than its
// highlight, and this module's are not: that is a difference, and it is
// this module's to have.
//
// Anything upstream answers `None` for is null here. Upstream's service
// maps a batch at once and, when anything in it raises, each reaction by
// itself, keeping `None` for those that raise again; so one reaction's
// failure is its own.
#include <emscripten/bind.h>
#include <emscripten/val.h>

#include <algorithm>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <boost/range/iterator_range.hpp>

#include <GraphMol/GraphMol.h>
#include <GraphMol/MolOps.h>
#include <GraphMol/SmilesParse/SmilesParse.h>
#include <GraphMol/SmilesParse/SmilesWrite.h>
#include <RDGeneral/RDLog.h>
#include <RDGeneral/versions.h>

using emscripten::val;

namespace {

std::string rdkitVersion() { return RDKit::rdkitVersion; }

// `Chem.MolFromSmiles(smiles, sanitize=sanitize)`: null where Python has None.
std::unique_ptr<RDKit::RWMol> fromSmiles(const std::string& smiles, bool sanitize) {
    std::unique_ptr<RDKit::RWMol> mol;
    try {
        // The Python wrapper's two-argument form: without sanitising, the
        // hydrogens are kept as well.
        mol.reset(RDKit::SmilesToMol(smiles, 0, sanitize));
    } catch (...) {
        mol.reset();
    }
    return mol;
}

// rxn-chem-utils `smiles_to_mol(smiles, sanitize=False)`: a molecule as
// written, with its radicals found. Throws where upstream raises.
std::unique_ptr<RDKit::RWMol> asWritten(const std::string& smiles) {
    auto mol = fromSmiles(smiles, false);
    if (smiles.empty() || !mol) throw std::runtime_error("InvalidSmiles");
    unsigned int failed = 0;
    RDKit::MolOps::sanitizeMol(*mol, failed, RDKit::MolOps::SANITIZE_FINDRADICALS);
    return mol;
}

// `re.split(r"(?<!-)>", reaction)`: at every `>` not after a `-`, which
// would be a dative bond.
std::vector<std::string> splitGroups(const std::string& reaction) {
    std::vector<std::string> groups(1);
    for (size_t i = 0; i < reaction.size(); ++i) {
        if (reaction[i] == '>' && (i == 0 || reaction[i - 1] != '-')) {
            groups.emplace_back();
        } else {
            groups.back().push_back(reaction[i]);
        }
    }
    return groups;
}

// `multicomponent_smiles_to_list`: at every `.`, and nothing for nothing.
std::vector<std::string> splitCompounds(const std::string& group) {
    std::vector<std::string> out;
    std::string one;
    for (char c : group) {
        if (c == '.') {
            if (!one.empty()) out.push_back(one);
            one.clear();
        } else {
            one.push_back(c);
        }
    }
    if (!one.empty()) out.push_back(one);
    return out;
}

std::string join(const std::vector<std::string>& parts) {
    std::string out;
    for (size_t i = 0; i < parts.size(); ++i) {
        if (i) out.push_back('.');
        out += parts[i];
    }
    return out;
}

// rxn-chem-utils `remove_atom_mapping`: `re.sub(r"(?<=[^\*])(:\d+)]", "]", smiles)`.
// A colon, digits and a `]`, after any character but `*`.
std::string removeAtomMapping(const std::string& smiles) {
    std::string out;
    size_t i = 0;
    while (i < smiles.size()) {
        if (smiles[i] == ':' && i > 0 && smiles[i - 1] != '*') {
            size_t j = i + 1;
            while (j < smiles.size() && smiles[j] >= '0' && smiles[j] <= '9') ++j;
            if (j > i + 1 && j < smiles.size() && smiles[j] == ']') {
                out.push_back(']');
                i = j + 1;
                continue;
            }
        }
        out.push_back(smiles[i]);
        ++i;
    }
    return out;
}

// rxn-chem-utils `canonicalize_smiles`, after `remove_atom_mapping`: read
// unsanitised, hydrogens removed without sanitising, then sanitised whole,
// then written. Throws where upstream raises, whatever it raises.
std::string canonicalCompound(const std::string& compound) {
    const std::string smiles = removeAtomMapping(compound);
    auto read = fromSmiles(smiles, false);
    if (smiles.empty() || !read) throw std::runtime_error("InvalidSmiles");
    unsigned int failed = 0;
    RDKit::MolOps::sanitizeMol(*read, failed, RDKit::MolOps::SANITIZE_NONE);
    std::unique_ptr<RDKit::ROMol> bare(RDKit::MolOps::removeHs(static_cast<const RDKit::ROMol&>(*read), false, false, false));
    RDKit::RWMol mol(*bare);
    RDKit::MolOps::sanitizeMol(mol);
    return RDKit::MolToSmiles(mol);
}

// One compound for the scorer: `{ types, bonds }`.
val molecule(const std::string& smiles) {
    auto mol = asWritten(smiles);
    val types = val::array();
    for (const auto atom : mol->atoms()) types.call<void>("push", atom->getAtomicNum());
    val bonds = val::array();
    for (const auto bond : mol->bonds()) {
        val pair = val::array();
        pair.call<void>("push", bond->getBeginAtomIdx());
        pair.call<void>("push", bond->getEndAtomIdx());
        bonds.call<void>("push", pair);
    }
    val out = val::object();
    out.set("types", types);
    out.set("bonds", bonds);
    return out;
}

val strings(const std::vector<std::string>& list) {
    val out = val::array();
    for (const auto& one : list) out.call<void>("push", one);
    return out;
}

// What the network is asked and what the scorer is told, for one reaction:
//
//   { reaction, reactants: [smiles], products: [smiles],
//     graph: { reactants: [{ types, bonds }], products: [...] } }
//
// `reaction` is the string the transformer was trained on. null where
// upstream answers None: not three groups, or a compound RDKit will not
// read or sanitise. (For the second upstream goes on with an empty
// reaction, and raises when it asks RDKit about the nothing either side of
// its arrow.)
//
// { unsupported } for a reaction in one of the two other formats
// rxn-chem-utils reads: extended SMILES (` |f:...|`) and fragment bonds
// (`~`). Upstream maps those; `expand_one` never writes them.
val prepare(const std::string& reaction) {
    if (reaction.find(" |") != std::string::npos || reaction.find('~') != std::string::npos) {
        val out = val::object();
        out.set("unsupported", std::string("a reaction with fragment bonds or an extended SMILES"));
        return out;
    }
    try {
        const auto groups = splitGroups(reaction);
        if (groups.size() != 3) return val::null();
        std::vector<std::string> reactants = splitCompounds(groups[0]);
        for (const auto& agent : splitCompounds(groups[1])) reactants.push_back(agent);
        std::vector<std::string> products = splitCompounds(groups[2]);
        for (auto* side : {&reactants, &products}) {
            for (auto& compound : *side) compound = canonicalCompound(compound);
            std::sort(side->begin(), side->end());
        }

        val graph = val::object();
        val left = val::array();
        for (const auto& one : reactants) left.call<void>("push", molecule(one));
        val right = val::array();
        for (const auto& one : products) right.call<void>("push", molecule(one));
        graph.set("reactants", left);
        graph.set("products", right);

        val out = val::object();
        out.set("reaction", join(reactants) + ">>" + join(products));
        out.set("reactants", strings(reactants));
        out.set("products", strings(products));
        out.set("graph", graph);
        return out;
    } catch (...) {
        return val::null();
    }
}

// The mapped reaction, from the string `prepare` made and the mapping:
// for each product atom, the reactant atom it came from or -1, both counted
// across their side's molecules in order. Each reactant atom some product
// atom names takes the number of the first that names it; each product atom
// takes its own place, from 1, or the number its reactant atom already
// has. null where upstream raises.
val writeMapped(const std::string& reaction, val vectorIn) {
    try {
        const auto vector = emscripten::vecFromJSArray<int>(vectorIn);
        const auto groups = splitGroups(reaction);
        if (groups.size() != 3) return val::null();
        std::vector<std::string> precursors = splitCompounds(groups[0]);
        for (const auto& agent : splitCompounds(groups[1])) precursors.push_back(agent);
        const std::vector<std::string> products = splitCompounds(groups[2]);

        std::map<int, int> shared;  // a product atom's place to the number it shares
        std::vector<std::string> mappedPrecursors;
        int i = -1;
        for (const auto& smiles : precursors) {
            auto mol = asWritten(smiles);
            for (auto atom : mol->atoms()) {
                ++i;
                const auto first = std::find(vector.begin(), vector.end(), i);
                if (first == vector.end()) continue;
                const int number = static_cast<int>(first - vector.begin()) + 1;
                atom->setAtomMapNum(number);
                for (auto later = std::find(first + 1, vector.end(), i); later != vector.end();
                     later = std::find(later + 1, vector.end(), i)) {
                    shared[static_cast<int>(later - vector.begin())] = number;
                }
            }
            mappedPrecursors.push_back(RDKit::MolToSmiles(*mol, true, false, -1, true));
        }

        std::vector<std::string> mappedProducts;
        i = -1;
        for (const auto& smiles : products) {
            auto mol = asWritten(smiles);
            for (auto atom : mol->atoms()) {
                ++i;
                const auto found = shared.find(i);
                atom->setAtomMapNum(found == shared.end() ? i + 1 : found->second);
            }
            mappedProducts.push_back(RDKit::MolToSmiles(*mol, true, false, -1, true));
        }
        return val(join(mappedPrecursors) + ">>" + join(mappedProducts));
    } catch (...) {
        return val::null();
    }
}

// The order `Chem.MolToSmiles(Chem.MolFromSmiles(smiles), isomericSmiles=True)`
// wrote the atoms in: for each position in the canonical SMILES, the atom's
// index in the SMILES given. null for what RDKit will not read.
val outputOrder(const std::string& smiles) {
    try {
        auto mol = fromSmiles(smiles, true);
        if (!mol) return val::null();
        RDKit::MolToSmiles(*mol, true);
        std::vector<unsigned int> order;
        mol->getProp(RDKit::common_properties::_smilesAtomOutputOrder, order);
        val out = val::array();
        for (unsigned int index : order) out.call<void>("push", index);
        return out;
    } catch (...) {
        return val::null();
    }
}

// A molecule read and written again, its atom maps kept: two spellings of
// one mapped molecule come out the same. Not upstream's; for a comparison.
// null for what RDKit will not read.
val respell(const std::string& smiles) {
    try {
        auto mol = fromSmiles(smiles, true);
        if (!mol) return val::null();
        return val(RDKit::MolToSmiles(*mol));
    } catch (...) {
        return val::null();
    }
}

// rdchiral_util.py `bond_to_label`.
std::string bondLabel(const RDKit::Bond* bond) {
    auto label = [](const RDKit::Atom* atom) {
        std::string out = std::to_string(atom->getAtomicNum());
        if (atom->getAtomMapNum()) out += std::to_string(atom->getAtomMapNum());
        return out;
    };
    std::string a = label(bond->getBeginAtom());
    std::string b = label(bond->getEndAtom());
    if (b < a) std::swap(a, b);
    return a + RDKit::SmilesWrite::GetBondSmiles(bond, -1, false, false) + b;
}

std::vector<std::string> bondLabels(const RDKit::ROMol& mol, const RDKit::Atom* atom) {
    std::vector<std::string> out;
    for (const auto& index : boost::make_iterator_range(mol.getAtomBonds(atom))) out.push_back(bondLabel(mol[index]));
    std::sort(out.begin(), out.end());
    return out;
}

// rdchiral_util.py `atoms_are_different`.
bool atomsAreDifferent(const RDKit::ROMol& molA, const RDKit::Atom* a, const RDKit::ROMol& molB, const RDKit::Atom* b) {
    if (RDKit::SmilesWrite::GetAtomSmiles(a, false, nullptr, false, true) !=
        RDKit::SmilesWrite::GetAtomSmiles(b, false, nullptr, false, true)) {
        return true;
    }
    if (a->getAtomicNum() != b->getAtomicNum()) return true;
    if (a->getTotalNumHs() != b->getTotalNumHs()) return true;
    if (a->getFormalCharge() != b->getFormalCharge()) return true;
    if (a->getDegree() != b->getDegree()) return true;
    if (a->getNumRadicalElectrons() != b->getNumRadicalElectrons()) return true;
    if (a->getIsAromatic() != b->getIsAromatic()) return true;
    return bondLabels(molA, a) != bondLabels(molB, b);
}

// What `expand_one` makes of one mapped reaction, given the target's output
// order:
//
//   { reacting_atoms: [n], reactants: smiles, product: smiles }
//
// `reacting_atoms` are the product's atoms that differ from the reactant
// atom of the same number, renumbered into the target's own SMILES; nothing
// when some product atom has no reactant atom. `reactants` and `product`
// are both sides renumbered the same way and written again. null where
// upstream raises, which there fails the whole expansion.
val reacting(const std::string& mapped, val orderIn) {
    try {
        const auto order = emscripten::vecFromJSArray<int>(orderIn);
        // `mapped_smiles.split(">")` into exactly three.
        std::vector<std::string> parts(1);
        for (char c : mapped) {
            if (c == '>') parts.emplace_back();
            else parts.back().push_back(c);
        }
        if (parts.size() != 3) return val::null();
        auto renumbered = [&order](int number) { return order.at(number - 1) + 1; };

        auto reactants = fromSmiles(parts[0], true);
        auto product = fromSmiles(parts[2], true);
        if (!reactants || !product) return val::null();

        std::map<int, const RDKit::Atom*> byNumber;
        for (const auto atom : reactants->atoms()) {
            if (atom->getAtomMapNum()) byNumber[atom->getAtomMapNum()] = atom;
        }
        std::vector<int> changed;
        bool unmapped = false;
        for (const auto atom : product->atoms()) {
            const int number = atom->getAtomMapNum();
            if (!number) continue;
            const auto found = byNumber.find(number);
            if (found == byNumber.end()) {
                unmapped = true;
                break;
            }
            if (atomsAreDifferent(*reactants, found->second, *product, atom)) changed.push_back(number);
        }
        val atoms = val::array();
        if (!unmapped) {
            for (int number : changed) atoms.call<void>("push", renumbered(number));
        }

        // Both sides read again and renumbered.
        auto left = fromSmiles(parts[0], true);
        auto right = fromSmiles(parts[2], true);
        if (!left || !right) return val::null();
        for (auto* mol : {left.get(), right.get()}) {
            for (auto atom : mol->atoms()) {
                if (atom->getAtomMapNum() > 0) atom->setAtomMapNum(renumbered(atom->getAtomMapNum()));
            }
        }
        val out = val::object();
        out.set("reacting_atoms", atoms);
        out.set("reactants", RDKit::MolToSmiles(*left));
        out.set("product", RDKit::MolToSmiles(*right));
        return out;
    } catch (...) {
        return val::null();
    }
}

}  // namespace

EMSCRIPTEN_BINDINGS(askcos_mapper_chem) {
    using namespace emscripten;
    function("rdkitVersion", &rdkitVersion);
    function("prepare", &prepare);
    function("write", &writeMapped);
    function("outputOrder", &outputOrder);
    function("reacting", &reacting);
    function("respell", &respell);
}

int main() {
    // Quiet RDKit's parse warnings; callers get failures as nulls.
    boost::logging::disable_logs("rdApp.*");
    return 0;
}
