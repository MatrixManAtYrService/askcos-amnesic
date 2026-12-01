// Build-time check of the chemistry module, run under node.
// usage: node test.mjs <chem.mjs> <rdchiral test_rdchiral_cases.json>
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [modulePath, casesPath] = process.argv.slice(2);
const { default: createChemModule } = await import(pathToFileURL(resolve(modulePath)).href);
const chem = await createChemModule();

let failures = 0;
const check = (name, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) {
    failures += 1;
    console.log(`FAIL ${name}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`);
  }
  return ok;
};

console.log(`RDKit ${chem.rdkitVersion()}`);

// rdchiral's own cases, run three times each as upstream's test does, to
// catch state leaking between runs of a reused Template and Product.
const cases = JSON.parse(readFileSync(casesPath, "utf8"));
let passed = 0;
for (const [i, c] of cases.entries()) {
  const template = new chem.Template(c.smarts);
  const product = new chem.Product(c.smiles);
  let ok = true;
  for (let repeat = 0; repeat < 3; repeat += 1) {
    ok = check(`rdchiral case ${i + 1} run ${repeat + 1}: ${c.description}`,
      template.run(product, false, true), c.expected) && ok;
  }
  if (ok) passed += 1;
  template.delete();
  product.delete();
}
console.log(`rdchiral cases: ${passed}/${cases.length} passed`);

check("canonSmiles", chem.canonSmiles("OC(=O)c1ccccc1OC(C)=O", true), "CC(=O)Oc1ccccc1C(=O)O");
check("canonSmiles strips maps", chem.canonSmiles("[CH3:1][OH:2]", true), "CO");
check("canonSmiles keeps maps", chem.canonSmiles("[CH3:1][OH:2]", false), "[CH3:1][OH:2]");
check("canonSmiles rejects junk", chem.canonSmiles("not a smiles", true), "");
check("morganBits rejects junk", chem.morganBits("not a smiles", 2, 2048, true), null);
const bits = chem.morganBits("CC(=O)Oc1ccccc1C(=O)O", 2, 2048, true);
check("morganBits is sorted and in range",
  bits.length > 0 && bits.every((b, i) => b >= 0 && b < 2048 && (i === 0 || b > bits[i - 1])), true);

// The three descriptors `expand_one` reads. What makes them *equivalent* is the
// comparison against upstream's own recorded values (docs/equivalence/
// expand_one.md); these checks pin the behaviours that have a reason to be the
// way they are, so a change of RDKit or of this file cannot move them quietly.
const near = (name, got, want, tol = 1e-3) => {
  const ok = typeof got === "number" && Math.abs(got - want) <= tol;
  if (!ok) {
    failures += 1;
    console.log(`FAIL ${name}\n  got  ${got}\n  want ${want} +/- ${tol}`);
  }
};

near("rmsMolwt of ethanol", chem.rmsMolwt("CCO"), 46.041865);
// The root mean square of one value repeated is that value, so this holds
// whatever the weight is -- it checks the mean and the root, not the chemistry.
check("rmsMolwt of a repeated fragment is the fragment",
  chem.rmsMolwt("CCO.CCO") === chem.rmsMolwt("CCO"), true);
near("rmsMolwt of two different fragments",
  chem.rmsMolwt("CCO.CC(=O)O"), Math.sqrt((46.041865 ** 2 + 60.021129 ** 2) / 2));
// Upstream prices and weighs the empty molecule rather than refusing it:
// `MolFromSmiles("")` is an empty molecule, not None, and it weighs nothing.
check("rmsMolwt of the empty SMILES", chem.rmsMolwt(""), 0);
check("rmsMolwt rejects junk", chem.rmsMolwt("not a smiles"), null);
check("rmsMolwt rejects junk in any fragment", chem.rmsMolwt("CCO.not a smiles"), null);

check("numRings of ethanol", chem.numRings("CCO"), 0);
check("numRings of benzene", chem.numRings("c1ccccc1"), 1);
check("numRings of naphthalene", chem.numRings("c1ccc2ccccc2c1"), 2);
check("numRings rejects junk", chem.numRings("not a smiles"), null);

// Benzene scoring zero for ring bonds is the point of the subtraction, not an
// accident: `IsInRing() - GetIsAromatic()` is 0 for every aromatic ring bond.
check("shape of benzene", chem.shape("c1ccccc1"),
  { heavyAtoms: 6, nonaromaticRingBonds: 0, chiralCenters: 0 });
check("shape of cyclohexane", chem.shape("C1CCCCC1"),
  { heavyAtoms: 6, nonaromaticRingBonds: 6, chiralCenters: 0 });
// Assigned centres only, which is what `FindMolChiralCenters` reports at its
// defaults: the same skeleton without the `@` is not counted.
check("shape counts an assigned centre", chem.shape("C[C@H](N)C(=O)O"),
  { heavyAtoms: 6, nonaromaticRingBonds: 0, chiralCenters: 1 });
check("shape ignores an unassigned centre", chem.shape("CC(N)C(=O)O"),
  { heavyAtoms: 6, nonaromaticRingBonds: 0, chiralCenters: 0 });
check("shape rejects junk", chem.shape("not a smiles"), null);

// A bad template must surface as a JS Error, not abort the module.
let threw = false;
try { new chem.Template("this is not a reaction"); } catch (e) { threw = e instanceof Error; }
check("bad template throws Error", threw, true);
check("module still usable after a throw", chem.canonSmiles("CCO", true), "CCO");

if (failures) {
  console.log(`${failures} check(s) failed`);
  process.exit(1);
}
console.log("all checks passed");
