// Chemistry module: RDKit plus rdchiral_cpp behind a small embind surface.
//
// The surface follows what the upstream Python services call, so that a
// module rewritten in Rust or JS can make the same calls the Python made:
//   canonSmiles      template_relevance/utils.py canonicalize_smiles
//   morganBits       AllChem.GetMorganFingerprintAsBitVect
//   Template/Product rdchiralReaction / rdchiralReactants
//   Template.run     rdchiralRun(rxn, prod, return_mapped=False)
//   Template.runMapped  rdchiralRun(..., return_mapped=True)
//
// Failures are thrown as JS Error objects carrying the C++ message.
#include <emscripten/bind.h>
#include <emscripten/val.h>

#include <memory>
#include <string>
#include <vector>

#include <DataStructs/ExplicitBitVect.h>
#include <GraphMol/Fingerprints/MorganFingerprints.h>
#include <GraphMol/GraphMol.h>
#include <GraphMol/SmilesParse/SmilesParse.h>
#include <GraphMol/SmilesParse/SmilesWrite.h>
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
