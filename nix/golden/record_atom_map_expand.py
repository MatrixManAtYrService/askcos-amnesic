"""Record what upstream's `expand_one` makes of the atom mapper's answers.

usage: upstream-python-expand_one record_atom_map_expand.py <recording.json>

The second half of `record_atom_map.py`'s recording, run inside
`tree_search/expand_one`'s own environment, because the block of
`expand_one_controller.py` that turns a mapped reaction into the target's
reacting atoms runs on that module's RDKit and not the mapper's. Adds to
each case that was mapped:

  expand: { order, reacting_atoms, mapped_smiles }

`get_reacting_atoms` is upstream's own function, imported. The lines around
it are the controller's "reacting atoms computation", which is inline there
and so is transcribed here: the target read and written once, its
`_smilesAtomOutputOrder`, both sides renumbered by it, and the product's
side written once for an expansion and used for every precursor after.
An expansion is a run of the corpus's lines with one target.

Where the controller would raise, the case holds `expand: { raised }`, and
upstream's route fails.
"""

import json
import os
import sys
from pathlib import Path

# `upstream-python-<module>` starts in the module's source; a script's own
# directory is what Python puts on the path.
sys.path.insert(0, os.getcwd())

import rdkit
from rdchiral_util import get_reacting_atoms
from rdkit import Chem

path = Path(sys.argv[1])
recording = json.loads(path.read_text())

target = None
for case in recording["cases"]:
    smiles = case["given"].split(">>")[-1]
    if smiles != target:
        # A new expansion: `mol = Chem.MolFromSmiles(smiles)` and
        # `Chem.MolToSmiles(mol, isomericSmiles=True)`, as the controller's
        # deduplication does long before this block.
        target = smiles
        mol = Chem.MolFromSmiles(smiles)
        Chem.MolToSmiles(mol, isomericSmiles=True)
        remapped_prod = None
    # The service's answer as the controller receives it: batched.
    mapped_smiles = case.get("batched") or ""
    if not mapped_smiles:
        case["expand"] = {"reacting_atoms": [], "mapped_smiles": ""}
        continue
    try:
        reacting_atoms = get_reacting_atoms(mapped_smiles)
        output_order = mol.GetProp("_smilesAtomOutputOrder")
        output_order = [int(c) for c in output_order.lstrip("[").rstrip("]").split(",") if c]
        reacting_atoms = [output_order[a - 1] + 1 for a in reacting_atoms]

        mapped_reacts, _, mapped_prod = mapped_smiles.split(">")
        r_mol = Chem.MolFromSmiles(mapped_reacts)
        for a in r_mol.GetAtoms():
            atom_map_num = a.GetAtomMapNum()
            if atom_map_num > 0:
                a.SetAtomMapNum(output_order[atom_map_num - 1] + 1)
        if not remapped_prod:
            p_mol = Chem.MolFromSmiles(mapped_prod)
            for a in p_mol.GetAtoms():
                atom_map_num = a.GetAtomMapNum()
                if atom_map_num > 0:
                    a.SetAtomMapNum(output_order[atom_map_num - 1] + 1)
            remapped_prod = Chem.MolToSmiles(p_mol)
        case["expand"] = {
            "order": output_order,
            "reacting_atoms": reacting_atoms,
            "mapped_smiles": Chem.MolToSmiles(r_mol) + ">>" + remapped_prod,
        }
    except Exception as error:
        case["expand"] = {"raised": f"{type(error).__name__}: {error}"}

recording["versions"]["expand_one_rdkit"] = rdkit.__version__
path.write_text(json.dumps(recording, indent=1) + "\n")
expanded = [case["expand"] for case in recording["cases"]]
print(
    json.dumps(
        {
            "cases": len(expanded),
            "mapped": sum(1 for one in expanded if one.get("mapped_smiles")),
            "raised": sum(1 for one in expanded if "raised" in one),
            "with_reacting_atoms": sum(1 for one in expanded if one.get("reacting_atoms")),
            "rdkit": rdkit.__version__,
        }
    )
)
