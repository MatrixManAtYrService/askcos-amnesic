// Build-time check of the forward predictor's chemistry module, under node.
// usage: node forward_test.mjs <chem.mjs> <weights dir>
//
// The weights' derivation recorded what upstream's own Python made of each
// line of `corpus/forward_wldn5.txt`: the graph it read and the molecules
// its editing wrote for each candidate. This module is held to those, as
// far as the two can be: the recording was made with nixpkgs' RDKit, and
// this module may be built with another, which numbers a molecule's atoms
// its own way. So:
//
//   - at the recording's RDKit, every graph and every product is the same,
//     or the build fails;
//   - at any other, the lines that could be read are the same lines, and
//     the products are counted and printed, not held to anything. What a
//     different RDKit changes is the fermenter's to measure, against the
//     service running the release upstream pins.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [modulePath, weightsDir] = process.argv.slice(2);
const { default: create } = await import(pathToFileURL(resolve(modulePath)).href);
const chem = await create();
const meta = JSON.parse(readFileSync(`${weightsDir}/meta.json`, "utf8"));
const { probes } = JSON.parse(readFileSync(`${weightsDir}/probes.json`, "utf8"));

let failures = 0;
const check = (name, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    failures += 1;
    console.log(`FAIL ${name}\n  got  ${JSON.stringify(got)?.slice(0, 600)}\n  want ${JSON.stringify(want)?.slice(0, 600)}`);
  }
};
const fails = (name, body) => {
  let threw = false;
  try { body(); } catch (error) { threw = error instanceof Error; }
  check(name, threw, true);
};

console.log(`RDKit ${chem.rdkitVersion()}; the probes were recorded with ${meta.probes.rdkit}, where a removed bond reads as ${meta.probes.removed_bond_reads_as_it_was ? "it was" : "nothing"}`);
check("the elements are upstream's", JSON.parse(chem.wlnElements()), meta.elements);

// Upstream's own test (`wln/predict_test.py`) holds `set_map` to this.
const propyl = JSON.parse(chem.wlnGraph("CCCBr.CCCO"));
check("set_map, upstream's own case", propyl.mapped, "[CH3:1][CH2:2][CH2:3][Br:4].[CH3:5][CH2:6][CH2:7][OH:8]");
check("a graph's sizes", [propyl.atoms, propyl.core_atoms.length, propyl.rank_atoms.length, propyl.kinds.length, propyl.components],
  [8, 8 * 82, 8 * 89, 6, 2]);
check("a full set of maps is kept",
  JSON.parse(chem.wlnGraph("[CH3:2][OH:1]")).mapped, "[OH:1][CH3:2]");
check("a partial set is replaced",
  [...JSON.parse(chem.wlnGraph("[CH3:7]O")).mapped.matchAll(/:(\d+)/g)].map((found) => Number(found[1])).sort(), [1, 2]);
check("of a reaction, the reactants",
  JSON.parse(chem.wlnGraph("CCCBr.CCCO>O>CCCOCCC")).mapped, propyl.mapped);
fails("no molecule", () => chem.wlnGraph("not a smiles"));
fails("no atoms", () => chem.wlnGraph(""));

// The bromide leaves and the ether forms: atoms 2-3 unbonded, 2-7 single.
// The oxygen is written as the hydroxyl it was, which read back is an
// ether's; the bromine is written bare, read back as HBr, and made bromide
// by the fifth of upstream's cleaning reactions.
const ether = JSON.parse(chem.wlnProducts(propyl.mapped, [1, 2, 2, 3, 0, 2, 7, 1], true));
check("an ether and a bromide", ether.products.map((one) => one.slice().sort()), [["CCCOCCC", "[Br-]"]]);
check("each named and weighed", Object.keys(ether.fragments).sort(), ["CCCOCCC", "[Br-]"]);
check("the name", ether.fragments.CCCOCCC[0], "CCCOCCC");
check("the weight", Math.abs(ether.fragments.CCCOCCC[1] - 102.177) < 1e-2, true);
// No change at all: nothing is focused on, and every reactant is left.
check("no edits", JSON.parse(chem.wlnProducts(propyl.mapped, [1, 0], true)).products, [["", "CCCBr", "CCCO"]]);

// UPSTREAM QUIRK: a pyridone O-methylated. Upstream decides whether the ring
// nitrogen gives up its hydrogen by asking the C=O bond its type after
// removing it. Where that memory still reads as a double bond the hydrogen
// goes and the product is a methoxypyridine; where it reads as nothing the
// hydrogen stays, the ring cannot be read back, and there is no product.
const pyridone = JSON.parse(chem.wlnGraph("O=c1cccc[nH]1.CI"));
check("the pyridone's atoms", pyridone.mapped, "[CH3:1][I:2].[O:3]=[c:4]1[cH:5][cH:6][cH:7][cH:8][nH:9]1");
const methylated = [1, 3, 0, 1, 0, 0, 2, 1, 2, 3, 1];
check("a removed bond read as it was",
  JSON.parse(chem.wlnProducts(pyridone.mapped, methylated, true)).products.map((one) => one.slice().sort()), [["COc1ccccn1", "[I-]"]]);
check("a removed bond read as nothing", JSON.parse(chem.wlnProducts(pyridone.mapped, methylated, false)).products, [["[I-]"]]);
check("still usable after a throw", JSON.parse(chem.wlnGraph("CCO")).atoms, 3);

// Upstream's own answers.
const same = chem.rdkitVersion() === meta.probes.rdkit;
const flat = (picked) => [picked.length, ...picked.flatMap((one) => [one.edits.length, ...one.edits.flat()])];
let graphs = 0, graphsSame = 0, candidates = 0, candidatesSame = 0, refusedBoth = 0;
for (const probe of probes) {
  const name = `${probe.model} ${JSON.stringify(probe.reactants)}`;
  let graph = null;
  try { graph = JSON.parse(chem.wlnGraph(probe.reactants)); } catch { graph = null; }
  if (!probe.graph) {
    // Fewer than four atoms is read here and refused by the networks.
    if (probe.fails !== "InvalidArgumentError") check(`${name}: unreadable to both`, graph, null);
    refusedBoth += 1;
    continue;
  }
  if (!graph) {
    check(`${name}: read by upstream`, "unreadable", "a graph");
    continue;
  }
  graphs += 1;
  const sameGraph = JSON.stringify(graph) === JSON.stringify(probe.graph);
  if (sameGraph) graphsSame += 1;
  else if (same) check(`${name}: the graph`, graph, probe.graph);
  if (!sameGraph) continue;
  // The same graph, so upstream's candidates are candidates of this one.
  const written = JSON.parse(chem.wlnProducts(graph.mapped, flat(probe.picked), meta.probes.removed_bond_reads_as_it_was));
  probe.picked.forEach((picked, i) => {
    candidates += 1;
    if (JSON.stringify(written.products[i]) === JSON.stringify(picked.products)) candidatesSame += 1;
    else if (same) check(`${name}: candidate ${picked.candidate}'s products`, written.products[i], picked.products);
  });
  if (same) {
    for (const [smiles, want] of Object.entries(probe.fragments)) {
      const got = written.fragments[smiles];
      if (got === undefined) continue; // an outcome's molecule of no atoms
      const ok = want === null ? got === null : got !== null && got[0] === want[0] && Math.abs(got[1] - want[1]) < 1e-9;
      if (!ok) check(`${name}: what ${JSON.stringify(smiles)} is`, got, want);
    }
  }
}
console.log(`${graphs} graphs, ${graphsSame} the same as upstream read; ${candidates} candidates of those, ${candidatesSame} written the same; ${refusedBoth} lines refused by both`);
check("there were probes to answer", graphs >= 40 && refusedBoth >= 5, true);
if (same) check("every candidate was held to upstream's", candidates > 3000 && candidates === candidatesSame, true);

if (failures) {
  console.log(`${failures} check(s) failed`);
  process.exit(1);
}
console.log("all checks passed");
