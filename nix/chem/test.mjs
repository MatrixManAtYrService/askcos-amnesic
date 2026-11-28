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
