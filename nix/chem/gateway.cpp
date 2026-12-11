// The gateway's own chemistry: what upstream's `askcos2_core` does with RDKit
// in its own process, and not through a module.
//
// Upstream's gateway imports RDKit itself (2026.3.6 in `Dockerfile_app`) for
// the routes a frontend calls between searches: `/api/rdkit/canonicalize`,
// `/api/rdkit/validate`, the molecular weights it adds to a saved result, and
// `/api/draw`. None of it is on a search's path, so it is a module of its
// own: the two modules a search runs on were measured against upstream as
// they are, and stay the bytes that were measured.
//
//   canonicalize   utils/rdkit.py `_canonicalize`
//   validate       utils/rdkit.py `RDKitUtil.validate`
//   exactMolWt     utils/tree_search_results_util.py `molecular_weight`
//   drawMolecule   utils/draw_impl.py `molecule_smiles_to_image`, in outline
//   drawReaction   utils/draw_impl.py `reaction_smiles_to_image`, in outline
//
// The first three are meant to answer as upstream answers. The two drawings
// are not: upstream's are several hundred lines of abbreviation, splitting,
// alignment and annotation over RDKit's drawer. A molecule's abbreviations
// are upstream's; for the rest these are RDKit's drawer
// with upstream's options and upstream's canvas size, and nothing else of
// that. They are held to "the right structure", not to the same picture.
#include <emscripten/bind.h>
#include <emscripten/val.h>

#include <algorithm>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include <GraphMol/ChemReactions/Reaction.h>
#include <GraphMol/Depictor/RDDepictor.h>
#include <GraphMol/ChemReactions/ReactionParser.h>
#include <GraphMol/Descriptors/MolDescriptors.h>
#include <GraphMol/Abbreviations/Abbreviations.h>
#include <GraphMol/GraphMol.h>
#include <GraphMol/MolDraw2D/MolDraw2DSVG.h>
#include <GraphMol/MolDraw2D/MolDraw2DUtils.h>
#include <GraphMol/MolOps.h>
#include <GraphMol/SmilesParse/SmilesParse.h>
#include <GraphMol/SmilesParse/SmilesWrite.h>
#include <RDGeneral/versions.h>

using emscripten::val;

namespace {

std::unique_ptr<RDKit::RWMol> parse(const std::string& smiles, bool sanitize = true) {
    std::unique_ptr<RDKit::RWMol> mol;
    try {
        RDKit::SmilesParserParams params;
        params.sanitize = sanitize;
        mol.reset(RDKit::SmilesToMol(smiles, params));
    } catch (...) {
        mol.reset();
    }
    return mol;
}

std::string rdkitVersion() { return RDKit::rdkitVersion; }

// null where upstream raises ValueError; "" for "", as upstream.
val canonicalize(const std::string& smiles, bool isomeric) {
    if (smiles.empty()) return val(std::string());
    auto mol = parse(smiles);
    if (!mol) return val::null();
    try {
        RDKit::SmilesWriteParams params;
        params.doIsomericSmiles = isomeric;
        std::string out = RDKit::MolToSmiles(*mol, params);
        if (out.empty()) return val::null();
        return val(out);
    } catch (...) {
        return val::null();
    }
}

// { correct_syntax, valid_chem_name }: parses unsanitised, and then sanitises.
val validate(const std::string& smiles) {
    val out = val::object();
    auto mol = parse(smiles, false);
    if (!mol) {
        out.set("correct_syntax", false);
        out.set("valid_chem_name", false);
        return out;
    }
    out.set("correct_syntax", true);
    bool valid = true;
    try {
        RDKit::MolOps::sanitizeMol(*mol);
    } catch (...) {
        valid = false;
    }
    out.set("valid_chem_name", valid);
    return out;
}

// Upstream parses, takes the exact weight, and on any exception parses again
// unsanitised, updates the property cache loosely and takes it anyway. null
// only for what will not parse at all.
val exactMolWt(const std::string& smiles) {
    try {
        auto mol = parse(smiles);
        if (mol) return val(RDKit::Descriptors::calcExactMW(*mol));
    } catch (...) {
    }
    try {
        auto mol = parse(smiles, false);
        if (!mol) return val::null();
        mol->updatePropertyCache(false);
        return val(RDKit::Descriptors::calcExactMW(*mol));
    } catch (...) {
        return val::null();
    }
}

// `get_options`: upstream's own defaults over RDKit's.
void dress(RDKit::MolDraw2DSVG& drawer, bool transparent) {
    auto& options = drawer.drawOptions();
    options.additionalAtomLabelPadding = 0.15;
    options.fixedBondLength = 16;
    options.bondLineWidth = 2;
    options.minFontSize = 14;
    options.maxFontSize = 14;
    if (transparent) options.clearBackground = false;
}

// `get_scaled_drawer`: a canvas the size of the molecule, with a lower bound
// so that a two-atom molecule is not a speck, at sixteen pixels a bond.
// Whoever shows the picture scales it to fit, so a canvas fitted tightly to
// methanol would show methanol the size of a steroid.
std::pair<int, int> canvasFor(RDKit::ROMol& mol) {
    if (!mol.getNumConformers()) RDDepict::compute2DCoords(mol);
    const auto& conformer = mol.getConformer();
    double xmin = 0, xmax = 0, ymin = 0, ymax = 0;
    for (unsigned i = 0; i < mol.getNumAtoms(); ++i) {
        const auto& at = conformer.getAtomPos(i);
        if (i == 0) {
            xmin = xmax = at.x;
            ymin = ymax = at.y;
        }
        xmin = std::min(xmin, at.x);
        xmax = std::max(xmax, at.x);
        ymin = std::min(ymin, at.y);
        ymax = std::max(ymax, at.y);
    }
    const double padding = 1.0;
    double xrange = xmax - xmin;
    double yrange = ymax - ymin;
    xrange = std::max(xrange, 1.5 + 0.75 * xrange) + padding + 2.0;
    yrange = std::max(yrange, 1.5) + padding;
    const double scale = 16;
    const double rdPadding = RDKit::MolDrawOptions().padding;
    return {static_cast<int>(scale * xrange * (1 + 2 * rdPadding)),
            static_cast<int>(scale * yrange * (1 + 2 * rdPadding))};
}

// `utils/draw_impl.py` `ABBREVIATIONS`: upstream's two of its own
// (`utils/draw_abbreviations.py`), then RDKit's defaults, in that order.
const std::vector<RDKit::Abbreviations::AbbreviationDefinition>& abbreviations() {
    static const auto all = [] {
        auto out = RDKit::Abbreviations::Utils::parseAbbreviations(
            "NHCF3 *[NH]C(F)(F)F NHCF<sub>3</sub> F<sub>3</sub>CNH\n"
            "NHMe *[NH]C NHMe MeNH");
        const auto defaults = RDKit::Abbreviations::Utils::getDefaultAbbreviations();
        out.insert(out.end(), defaults.begin(), defaults.end());
        return out;
    }();
    return all;
}

// SVG text, or null when the SMILES is not a molecule.
//
// `mol_to_image` as `molecule_smiles_to_image` calls it for a molecule with
// nothing highlighted: atom maps cleared, then functional groups condensed
// to their abbreviations (NHAc, OMe) over at most 0.4 of the atoms, which is
// `condense_abbreviations` with no abstract-group label in play. The canvas
// is sized after, to the molecule as it will be drawn.
val drawMolecule(const std::string& smiles, bool transparent) {
    try {
        auto mol = parse(smiles);
        if (!mol) return val::null();
        for (auto atom : mol->atoms()) atom->setAtomMapNum(0);
        RDKit::Abbreviations::condenseMolAbbreviations(*mol, abbreviations(), 0.4, true);
        const auto size = canvasFor(*mol);
        RDKit::MolDraw2DSVG drawer(size.first, size.second);
        dress(drawer, transparent);
        RDKit::MolDraw2DUtils::prepareAndDrawMolecule(drawer, *mol);
        drawer.finishDrawing();
        return val(drawer.getDrawingText());
    } catch (...) {
        return val::null();
    }
}

// SVG text, or null when the text is not a reaction. `asSmarts` reads it as
// a template.
val drawReaction(const std::string& smiles, bool asSmarts, bool transparent) {
    try {
        std::unique_ptr<RDKit::ChemicalReaction> reaction(
            RDKit::RxnSmartsToChemicalReaction(smiles, nullptr, !asSmarts));
        if (!reaction) return val::null();
        RDKit::MolDraw2DSVG drawer(900, 300);
        dress(drawer, transparent);
        drawer.drawReaction(*reaction);
        drawer.finishDrawing();
        return val(drawer.getDrawingText());
    } catch (...) {
        return val::null();
    }
}

}  // namespace

EMSCRIPTEN_BINDINGS(askcos_gateway_chem) {
    using namespace emscripten;
    function("rdkitVersion", &rdkitVersion);
    function("canonicalize", &canonicalize);
    function("validate", &validate);
    function("exactMolWt", &exactMolWt);
    function("drawMolecule", &drawMolecule);
    function("drawReaction", &drawReaction);
}
