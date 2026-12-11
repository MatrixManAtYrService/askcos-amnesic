// Build-time check of the gateway's chemistry module, under node.
// usage: node gateway_test.mjs <chem.mjs>
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const { default: create } = await import(pathToFileURL(resolve(process.argv[2])).href);
const chem = await create();
let failures = 0;
const check = (name, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    failures += 1;
    console.log(`FAIL ${name}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`);
  }
};
const near = (name, got, want) => {
  if (typeof got !== "number" || Math.abs(got - want) > 1e-6) {
    failures += 1;
    console.log(`FAIL ${name}: ${got}, wanted ${want}`);
  }
};

console.log(`RDKit ${chem.rdkitVersion()}`);
check("canonicalize", chem.canonicalize("OC(=O)c1ccccc1OC(C)=O", true), "CC(=O)Oc1ccccc1C(=O)O");
check("canonicalize, stereo kept", chem.canonicalize("N[C@@H](C)C(=O)O", true), "C[C@H](N)C(=O)O");
check("canonicalize, stereo dropped", chem.canonicalize("N[C@@H](C)C(=O)O", false), "CC(N)C(=O)O");
check("canonicalize, empty", chem.canonicalize("", true), "");
check("canonicalize, not a molecule", chem.canonicalize("not a molecule", true), null);
check("validate", chem.validate("CCO"), { correct_syntax: true, valid_chem_name: true });
// Five bonds to a carbon: it reads, and it is not a molecule.
check("validate, bad valence", chem.validate("C(C)(C)(C)(C)C"), { correct_syntax: true, valid_chem_name: false });
check("validate, bad syntax", chem.validate("C(("), { correct_syntax: false, valid_chem_name: false });
// Descriptors.ExactMolWt, RDKit 2026.03: ethanol and aspirin.
near("exactMolWt ethanol", chem.exactMolWt("CCO"), 46.041864812);
near("exactMolWt aspirin", chem.exactMolWt("CC(=O)Oc1ccccc1C(=O)O"), 180.042258736);
// Read unsanitised: a five-bonded carbon with no hydrogen and five methyls,
// C6H15 by arithmetic.
near("exactMolWt, unsanitisable", chem.exactMolWt("C(C)(C)(C)(C)C"), 6 * 12 + 15 * 1.00782503207);
check("exactMolWt, unreadable", chem.exactMolWt("C(("), null);

const molecule = chem.drawMolecule("CC(=O)Oc1ccccc1C(=O)O", true);
if (typeof molecule !== "string" || !molecule.includes("<svg") || !molecule.includes("</svg>")) {
  failures += 1;
  console.log("FAIL drawMolecule gave no SVG");
}
// Functional groups are condensed to abbreviations as upstream's drawer
// condenses them, so a drawing has the bonds that are left. The counts are
// from RDKit in Python (2025.03.6), asked what upstream's `mol_to_image`
// asks: `CondenseMolAbbreviations` over upstream's two abbreviations and
// RDKit's defaults, at a coverage of 0.4. In comments, what was condensed.
const bondsOf = (svg) => new Set((svg.match(/class='bond-\d+/g) ?? []).map((b) => b.split("-")[1])).size;
const condensed = {
  "CC(=O)Oc1ccccc1C(=O)O": 8, // OAc, CO2H
  "CC(=O)Nc1ccc(O)cc1": 8, // NHAc
  "COc1ccc(NC(C)=O)cc1": 8, // NHAc, OMe
  "CC(C)Cc1ccc(cc1)C(C)C(=O)O": 11, // iPr, CO2H
  "CNc1ccccc1": 7, // NHMe, upstream's own
  "CCO": 2,
  "FC(F)(F)c1ccccc1": 10,
  "CC(=O)OC(C)=O": 6,
  "O=C(O)c1ccccc1O": 8, // CO2H
  "CC(C)(C)OC(=O)N1CCCC1": 9, // tBu
};
for (const [smiles, bonds] of Object.entries(condensed)) {
  check(`drawMolecule condenses ${smiles} as upstream's drawer does`, bondsOf(chem.drawMolecule(smiles, true)), bonds);
}
// A molecule with atom maps is drawn without them, and condensed the same.
check("drawMolecule clears atom maps", bondsOf(chem.drawMolecule("[CH3:1][C:2](=[O:3])[NH:4]c1ccc(O)cc1", true)), 8);
if (molecule.includes("<rect")) {
  failures += 1;
  console.log("FAIL a transparent drawing has a background");
}
if (!chem.drawMolecule("CCO", false).includes("<rect")) {
  failures += 1;
  console.log("FAIL an opaque drawing has no background");
}
// The canvas follows the molecule, with a floor: methanol's is smaller than
// aspirin's and is not a speck.
const sizeOf = (svg) => [/width='(\d+)px'/.exec(svg)?.[1], /height='(\d+)px'/.exec(svg)?.[1]].map(Number);
const [smallW, smallH] = sizeOf(chem.drawMolecule("CO", true));
const [largeW, largeH] = sizeOf(molecule);
if (!(smallW >= 60 && smallH >= 40 && smallW < largeW && smallH <= largeH)) {
  failures += 1;
  console.log(`FAIL canvas sizes: methanol ${smallW}x${smallH}, aspirin ${largeW}x${largeH}`);
}
check("drawMolecule, unreadable", chem.drawMolecule("C((", true), null);
const reaction = chem.drawReaction("CC(=O)O.OCC>>CC(=O)OCC", false, true);
if (typeof reaction !== "string" || !reaction.includes("<svg")) {
  failures += 1;
  console.log("FAIL drawReaction gave no SVG");
}
check("drawReaction, unreadable", chem.drawReaction("not>>a reaction((", false, true), null);
const template = chem.drawReaction("[C:1][OH:2]>>[C:1][O:2]C", true, true);
if (typeof template !== "string" || !template.includes("<svg")) {
  failures += 1;
  console.log("FAIL drawReaction gave no SVG for a template");
}

console.log(failures ? `${failures} failure(s)` : "gateway chem: ok");
process.exit(failures ? 1 : 0);
