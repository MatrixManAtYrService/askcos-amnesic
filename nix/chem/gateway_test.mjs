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
// Thirteen heavy atoms, thirteen bonds.
const bonds = (molecule.match(/class='bond-\d+/g) ?? []).map((b) => b.split("-")[1]);
check("drawMolecule draws every bond", new Set(bonds).size, 13);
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
