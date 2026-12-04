"""How upstream's planner spells each of a list of molecules.

    nix run .#upstream-python-mcts -- nix/golden/spell.py smiles.json spelling.json

Run in the planner's own environment because that is the point: upstream's
planners pin RDKit 2026.3.6, while its template service, and so the port's
chemistry, are 2021.03.5, and the two do not always write one molecule the same
way. The function is the planner's own (`mcts_controller.canonicalize_smiles`),
which gives `""` for what it cannot read; that is recorded as `null`.
"""
import json
import os
import sys

# The launcher leaves the shell in the module's pinned source; a script's own
# directory, not the working one, is what Python puts on the path.
sys.path.insert(0, os.getcwd())

from mcts_controller import canonicalize_smiles

asked = json.load(open(sys.argv[1]))
json.dump({smiles: canonicalize_smiles(smiles) or None for smiles in asked}, open(sys.argv[2], "w"))
