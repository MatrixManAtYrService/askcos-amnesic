// Build-time check of the atom mapper's chemistry module, under node.
// usage: node mapper_test.mjs <chem.mjs>
//
// What can be said without upstream: the string handling (groups,
// compounds, atom maps removed), the shape of what the scorer is told, and
// three cases of `expand_one`'s arithmetic worked by hand, one of them the
// example in upstream's own comment. Whether a canonical SMILES or a mapped
// one is spelled as upstream spells it is not asked here: that is held to a
// recording of upstream's interpreter (`nix/atom_map_rxnmapper`).
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [modulePath] = process.argv.slice(2);
const { default: create } = await import(pathToFileURL(resolve(modulePath)).href);
const chem = await create();

let failures = 0;
const check = (name, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    failures += 1;
    console.log(`FAIL ${name}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`);
  }
};
const numbers = (smiles) => [...smiles.matchAll(/:(\d+)\]/g)].map((found) => Number(found[1])).sort((a, b) => a - b);

console.log(`RDKit ${chem.rdkitVersion()}`);

// -- prepare ----------------------------------------------------------------------
const ester = chem.prepare("OCC.CC(=O)O>>CC(=O)OCC");
check("canonical and sorted", ester.reaction, "CC(=O)O.CCO>>CCOC(C)=O");
check("the compounds", [ester.reactants, ester.products], [["CC(=O)O", "CCO"], ["CCOC(C)=O"]]);
check("the acid's atoms", ester.graph.reactants[0], { types: [6, 6, 8, 8], bonds: [[0, 1], [1, 2], [1, 3]] });
check("the product's atoms", ester.graph.products[0].types, [6, 6, 8, 6, 6, 8]);
check("the product's bonds", ester.graph.products[0].bonds.length, 5);

check("atom maps are removed", chem.prepare("[CH3:1][OH:2]>>[CH3:7][OH:12]").reaction, "CO>>CO");
check("a wildcard's map is not", chem.prepare("[*:1]C>>C").reaction.includes(":1"), true);
check("agents join the reactants", chem.prepare("CCO>O>CC=O").reaction, "CCO.O>>CC=O");
check("explicit hydrogens go", chem.prepare("[H]C([H])([H])O>>CO").reaction, "CO>>CO");
check("empty compounds are nothing", chem.prepare("CO..>>.CO").reaction, "CO>>CO");
check("a dative bond is not an arrow", chem.prepare("N->[Cu]>>N->[Cu]") !== null, true);

check("two groups", chem.prepare("CC>CC"), null);
check("four groups", chem.prepare("C>C>C>C"), null);
check("unreadable", chem.prepare("C(C>>CC"), null);
check("unsanitisable", chem.prepare("CN(C)(C)(C)C>>CC"), null);
check("fragment bonds are named", Object.keys(chem.prepare("[Na+]~[Cl-]>>CC")), ["unsupported"]);
check("an extended SMILES is named", Object.keys(chem.prepare("CC>>CC |f:0.1|")), ["unsupported"]);

// -- write ------------------------------------------------------------------------
const written = chem.write("CC(=O)O.CCO>>CCOC(C)=O", [5, 4, 6, 1, 0, 2]);
const [left, right] = written.split(">>");
check("every product atom is numbered", numbers(right), [1, 2, 3, 4, 5, 6]);
check("the reactant atoms named are numbered", numbers(left), [1, 2, 3, 4, 5, 6]);
check("two reactants still", left.split(".").length, 2);
check("the acid's leaving oxygen is not", (left.match(/O/g) ?? []).length - (left.match(/O[H\d]*:/g) ?? []).length, 1);

const partly = chem.write("CC(=O)O.CCO>>CCOC(C)=O", [5, 4, 6, -1, -1, -1]);
check("an unmapped product atom keeps its own number", numbers(partly.split(">>")[1]), [1, 2, 3, 4, 5, 6]);
check("and the reactants only what was named", numbers(partly.split(">>")[0]), [1, 2, 3]);

// Two product atoms naming one reactant atom: the first's number for both.
const shared = chem.write("CO>>CO", [0, 0]);
check("a shared reactant atom", [numbers(shared.split(">>")[0]), numbers(shared.split(">>")[1])], [[1], [1, 1]]);
check("not a reaction", chem.write("CO", [0]), null);

// -- outputOrder ------------------------------------------------------------------
check("an order", chem.outputOrder("OCC"), [2, 1, 0]);
// expand_one_controller.py's own example.
check("upstream's example", chem.outputOrder("C1=CC=C2C=C(C=CC2=C1)OCC"), [12, 11, 10, 5, 6, 7, 8, 9, 0, 1, 2, 3, 4]);
check("unreadable", chem.outputOrder("C(C"), null);

// -- reacting ---------------------------------------------------------------------
// An esterification, numbered as a mapper would: the carbonyl carbon changes
// what it is bonded to, the alcohol's oxygen loses its hydrogen.
const mapped = "[CH3:1][C:2](=[O:3])[OH].[CH3:6][CH2:5][OH:4]>>[CH3:1][C:2](=[O:3])[O:4][CH2:5][CH3:6]";
const same = chem.reacting(mapped, [0, 1, 2, 3, 4, 5]);
check("the atoms that change", same.reacting_atoms, [2, 4]);
check("both sides come back numbered", [numbers(same.reactants), numbers(same.product)], [[1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6]]);
const turned = chem.reacting(mapped, [5, 4, 3, 2, 1, 0]);
check("renumbered by the order", turned.reacting_atoms, [5, 3]);
check("and so are the sides", [numbers(turned.reactants), numbers(turned.product)], [[1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6]]);
// A reactant atom numbered past the order: upstream's index is out of range.
check("a number past the order", chem.reacting(mapped.replace("[OH]", "[OH:8]"), [0, 1, 2, 3, 4, 5]), null);
// A product atom whose number no reactant has: nothing is said to change.
check("an atom from nowhere", chem.reacting("[CH3:1][OH:2]>>[CH3:1][O:2][CH3:3]", [0, 1, 2]).reacting_atoms, []);
check("an order too short", chem.reacting(mapped, [0, 1]), null);
check("not a reaction", chem.reacting("CO", [0, 1]), null);

// -- respell ----------------------------------------------------------------------
check("two spellings of one mapped molecule", chem.respell("[OH:2][CH3:1]"), chem.respell("[CH3:1][OH:2]"));
check("another numbering is another molecule", chem.respell("[CH3:2][OH:1]") === chem.respell("[CH3:1][OH:2]"), false);
check("unreadable", chem.respell("C(C"), null);

if (failures) {
  console.log(`${failures} failure(s)`);
  process.exit(1);
}
console.log("mapper chemistry: ok");
