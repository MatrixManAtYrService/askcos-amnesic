// Chemistry module: RDKit plus rdchiral_cpp behind a small embind surface.
//
// The surface follows what the upstream Python services call, so that a
// module rewritten in Rust or JS can make the same calls the Python made:
//   canonSmiles      template_relevance/utils.py canonicalize_smiles
//   morganBits       AllChem.GetMorganFingerprintAsBitVect
//   unmappedSmiles   context_recommender/app/v1/services/predictor.py smiles_to_fp
//   Template/Product rdchiralReaction / rdchiralReactants
//   Template.run     rdchiralRun(rxn, prod, return_mapped=False)
//   Template.runMapped  rdchiralRun(..., return_mapped=True)
//   rmsMolwt         expand_one/descriptors_util.py rms_molecular_weight
//   numRings         expand_one/descriptors_util.py number_of_rings
//   shape            expand_one_controller.py _get_relevance's heuristic branch
//
// Failures are thrown as JS Error objects carrying the C++ message.
//
// The three descriptor calls return **null** where upstream raises, rather than
// throwing: upstream reaches all three through `Chem.MolFromSmiles(...)` without
// checking for None, so an unreadable fragment is an `AttributeError` out of a
// worker there. Null says the same thing without deciding what the caller does
// with it; see docs/equivalence/expand_one.md, which records the port's choice.
#include <emscripten/bind.h>
#include <emscripten/val.h>

#include <cmath>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include <DataStructs/ExplicitBitVect.h>
#include <GraphMol/Descriptors/MolDescriptors.h>
#include <GraphMol/Fingerprints/MorganFingerprints.h>
#include <GraphMol/GraphMol.h>
#include <GraphMol/MolOps.h>
#include <GraphMol/RingInfo.h>
#include <GraphMol/SmilesParse/SmilesParse.h>
#include <GraphMol/SmilesParse/SmilesWrite.h>
#include <RDGeneral/types.h>
#include <RDGeneral/RDLog.h>
#include <RDGeneral/versions.h>

#include <rdchiral/rdchiral.hpp>

using emscripten::val;

namespace {

[[noreturn]] void fail(const std::string& message) {
    val::global("Error").new_(message).throw_();
    __builtin_unreachable();
}

// Run `body`, turning any C++ exception into a JS Error.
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

std::unique_ptr<RDKit::RWMol> parse(const std::string& smiles) {
    std::unique_ptr<RDKit::RWMol> mol;
    try {
        mol.reset(RDKit::SmilesToMol(smiles));
    } catch (...) {
        mol.reset();
    }
    return mol;
}

std::string rdkitVersion() { return RDKit::rdkitVersion; }

// Returns "" when the SMILES does not parse, as the Python does.
std::string canonSmiles(const std::string& input, bool removeAtomMaps) {
    return guarded("canonSmiles", [&] {
        std::string smiles;
        for (char c : input) {
            if (!isspace(static_cast<unsigned char>(c))) smiles.push_back(c);
        }
        auto mol = parse(smiles);
        if (!mol) return std::string();
        if (removeAtomMaps) {
            for (auto atom : mol->atoms()) atom->setAtomMapNum(0);
        }
        std::string out = RDKit::MolToSmiles(*mol, true);
        // Upstream canonicalises twice: stereo sometimes needs a second pass.
        auto again = parse(out);
        if (again) out = RDKit::MolToSmiles(*again, true);
        return out;
    });
}

// One side of a reaction as the condition recommender spells it before it
// fingerprints it: parsed, its atom maps cleared, written once. Not
// `canonSmiles`, which strips whitespace first and writes twice; a molecule
// whose stereo changes on the second writing would be fingerprinted as
// another. null when the SMILES does not parse, where upstream's Python
// raises on `None.GetAtoms()`.
val unmappedSmiles(const std::string& smiles) {
    return guarded("unmappedSmiles", [&] {
        auto mol = parse(smiles);
        if (!mol) return val::null();
        for (auto atom : mol->atoms()) atom->setAtomMapNum(0);
        return val(RDKit::MolToSmiles(*mol, true));
    });
}

// Indices of the set bits, ascending. null when the SMILES does not parse.
val morganBits(const std::string& smiles, unsigned radius, unsigned nBits, bool useChirality) {
    return guarded("morganBits", [&] {
        auto mol = parse(smiles);
        if (!mol) return val::null();
        std::unique_ptr<ExplicitBitVect> fp(RDKit::MorganFingerprints::getFingerprintAsBitVect(
            *mol, radius, nBits, nullptr, nullptr, useChirality));
        val bits = val::array();
        for (unsigned i = 0; i < nBits; ++i) {
            if (fp->getBit(i)) bits.call<void>("push", i);
        }
        return bits;
    });
}

// Upstream's `molecular_weight` for one fragment, fallback parse included.
//
// The Python reads: parse, take `Descriptors.ExactMolWt`, and on *any*
// exception parse again with `sanitize=False`, call
// `UpdatePropertyCache(strict=False)` and take the weight anyway. The first
// parse returning None does not raise by itself — `ExactMolWt(None)` does, and
// that is what sends it down the fallback. So a molecule RDKit refuses to
// sanitise still gets a weight, and only a SMILES that will not parse at all
// comes back empty. Both of those are mirrored here, because the fallback is
// not a guard: it changes the answer for valences RDKit dislikes.
std::optional<double> molWeight(const std::string& smiles) {
    if (auto mol = parse(smiles)) {
        try {
            return RDKit::Descriptors::calcExactMW(*mol);
        } catch (...) {
            // fall through to the unsanitised parse, as the Python does
        }
    }
    std::unique_ptr<RDKit::RWMol> raw;
    try {
        RDKit::SmilesParserParams params;
        params.sanitize = false;
        raw.reset(RDKit::SmilesToMol(smiles, params));
        if (!raw) return std::nullopt;
        raw->updatePropertyCache(false);
        return RDKit::Descriptors::calcExactMW(*raw);
    } catch (...) {
        return std::nullopt;
    }
}

// Upstream's `rms_molecular_weight`: the root mean square over `.`-separated
// fragments. null when any fragment has no weight, which is where upstream's
// `np.square` over a list holding None raises a TypeError.
//
// Note that an empty SMILES is not that case: RDKit parses "" to an empty
// molecule weighing 0.0, so upstream answers 0.0 for it, and so does this.
//
// The sum is sequential. numpy's `mean` switches to pairwise summation above
// eight elements, so a molecule with nine or more fragments could differ in
// the last bits of the mantissa; the comparison's tolerance covers that and
// the fragment counts on the search path are single digits.
val rmsMolwt(const std::string& smiles) {
    return guarded("rmsMolwt", [&]() -> val {
        double total = 0.0;
        size_t count = 0;
        size_t start = 0;
        while (true) {
            size_t dot = smiles.find('.', start);
            std::string fragment =
                smiles.substr(start, dot == std::string::npos ? std::string::npos : dot - start);
            auto weight = molWeight(fragment);
            if (!weight) return val::null();
            total += *weight * *weight;
            ++count;
            if (dot == std::string::npos) break;
            start = dot + 1;
        }
        return val(std::sqrt(total / static_cast<double>(count)));
    });
}

// Upstream's `number_of_rings`: `mol.GetRingInfo().NumRings()`, the SSSR count
// that sanitisation leaves behind. null where upstream raises on a None mol.
val numRings(const std::string& smiles) {
    return guarded("numRings", [&]() -> val {
        auto mol = parse(smiles);
        if (!mol) return val::null();
        return val(static_cast<double>(mol->getRingInfo()->numRings()));
    });
}

// The three numbers `_get_relevance`'s heuristic branch reads off a fragment
// it could not price: `{heavyAtoms, nonaromaticRingBonds, chiralCenters}`.
//
// `nonaromaticRingBonds` is upstream's
// `sum(b.IsInRing() - b.GetIsAromatic() for b in mol.GetBonds())`, which is a
// difference of booleans and so **not** a ring-bond count: an aromatic ring
// bond contributes 1 - 1 == 0, and benzene scores zero. It is signed on
// purpose, because an aromatic bond outside a ring would contribute -1 and
// upstream's `np.power(-1, 1.5)` is nan. Mirroring the arithmetic keeps that
// nan reachable instead of quietly flooring it at zero.
//
// `chiralCenters` is `len(Chem.FindMolChiralCenters(mol))` at its defaults,
// which in this RDKit is the legacy implementation: assign stereochemistry
// with `force=True` and no possible-centre flagging, then count the atoms
// carrying a `_CIPCode`. So it counts *assigned* centres only.
val shape(const std::string& smiles) {
    return guarded("shape", [&]() -> val {
        auto mol = parse(smiles);
        if (!mol) return val::null();

        long long ringBonds = 0;
        for (const auto bond : mol->bonds()) {
            const bool inRing = mol->getRingInfo()->numBondRings(bond->getIdx()) != 0;
            ringBonds += static_cast<long long>(inRing) - static_cast<long long>(bond->getIsAromatic());
        }

        RDKit::MolOps::assignStereochemistry(*mol, /*cleanIt=*/false, /*force=*/true,
                                             /*flagPossibleStereoCenters=*/false);
        unsigned centers = 0;
        for (const auto atom : mol->atoms()) {
            if (atom->hasProp(RDKit::common_properties::_CIPCode)) ++centers;
        }

        val out = val::object();
        out.set("heavyAtoms", static_cast<double>(mol->getNumHeavyAtoms()));
        out.set("nonaromaticRingBonds", static_cast<double>(ringBonds));
        out.set("chiralCenters", static_cast<double>(centers));
        return out;
    });
}

class Product {
  public:
    explicit Product(const std::string& smiles)
        : inner(guarded("Product", [&] { return std::make_unique<rdchiral::Reactants>(smiles); })) {}
    std::string smiles() const {
        return guarded("Product.smiles", [&] { return inner->smiles(); });
    }
    std::unique_ptr<rdchiral::Reactants> inner;
};

class Template {
  public:
    explicit Template(const std::string& smarts)
        : inner(guarded("Template", [&] { return std::make_unique<rdchiral::Reaction>(smarts); })) {}

    val run(Product& product, bool keepMapnums, bool combineEnantiomers) {
        return guarded("Template.run", [&] {
            auto result = inner->run(*product.inner, keepMapnums, combineEnantiomers);
            val out = val::array();
            for (const auto& smiles : result.first) out.call<void>("push", smiles);
            return out;
        });
    }

    // [{smiles, mapped, atoms}] in rdchiral's outcome order.
    val runMapped(Product& product, bool keepMapnums, bool combineEnantiomers) {
        return guarded("Template.runMapped", [&] {
            auto result = inner->run(*product.inner, keepMapnums, combineEnantiomers);
            val out = val::array();
            for (const auto& smiles : result.first) {
                val entry = val::object();
                entry.set("smiles", smiles);
                auto found = result.second.find(smiles);
                if (found != result.second.end()) {
                    entry.set("mapped", found->second.first);
                    val atoms = val::array();
                    for (int a : found->second.second) atoms.call<void>("push", a);
                    entry.set("atoms", atoms);
                }
                out.call<void>("push", entry);
            }
            return out;
        });
    }

    std::string smarts() const { return inner->smarts(); }

  private:
    std::unique_ptr<rdchiral::Reaction> inner;
};

}  // namespace

EMSCRIPTEN_BINDINGS(askcos_chem) {
    using namespace emscripten;
    function("rdkitVersion", &rdkitVersion);
    function("canonSmiles", &canonSmiles);
    function("morganBits", &morganBits);
    function("unmappedSmiles", &unmappedSmiles);
    function("rmsMolwt", &rmsMolwt);
    function("numRings", &numRings);
    function("shape", &shape);
    class_<Product>("Product").constructor<const std::string&>().function("smiles", &Product::smiles);
    class_<Template>("Template")
        .constructor<const std::string&>()
        .function("run", &Template::run)
        .function("runMapped", &Template::runMapped)
        .function("smarts", &Template::smarts);
}

int main() {
    // Quiet RDKit's parse warnings; callers get failures as return values.
    boost::logging::disable_logs("rdApp.*");
    return 0;
}
