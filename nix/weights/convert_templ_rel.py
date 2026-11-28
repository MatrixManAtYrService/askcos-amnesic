"""Convert a template relevance .mar archive into browser assets.

usage: convert_templ_rel.py <unpacked .mar dir> <out dir>

Writes:
  model.onnx       the network; input "fingerprint" [batch, fp_size] float32,
                   output "logits" [batch, n_templates] (unnormalised, as upstream)
  templates.jsonl  templates in index order, "references" dropped as the
                   upstream handler drops them on load
  meta.json        fingerprint parameters and sizes

The network is built by the archive's own models.py from the checkpoint's own
training args, so nothing about its shape is restated here. The exported graph
is then run with ONNX Runtime and compared against PyTorch.
"""
import json
import sys
from pathlib import Path

import numpy as np
import torch

mar_dir, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
out_dir.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(mar_dir))

from models import TemplRel  # noqa: E402  (from the archive)

state = torch.load(mar_dir / "model_latest.pt", map_location="cpu", weights_only=False)
args = state["args"]
model = TemplRel(args)
model.load_state_dict({k.replace("module.", ""): v for k, v in state["state_dict"].items()})
model.eval()

example = torch.zeros(1, args.fp_size, dtype=torch.float32)
torch.onnx.export(
    model,
    (example,),
    str(out_dir / "model.onnx"),
    input_names=["fingerprint"],
    output_names=["logits"],
    dynamic_axes={"fingerprint": {0: "batch"}, "logits": {0: "batch"}},
    opset_version=13,
    dynamo=False,
)

n_templates = 0
with open(mar_dir / "templates.jsonl") as src, open(out_dir / "templates.jsonl", "w") as dst:
    for line in src:
        template = json.loads(line)
        template.pop("references", None)
        assert template["index"] == n_templates, "templates are not in index order"
        dst.write(json.dumps(template, separators=(",", ":")) + "\n")
        n_templates += 1
assert n_templates == args.n_templates, (n_templates, args.n_templates)

# Round-trip check on binary fingerprints of realistic density.
import onnxruntime  # noqa: E402

rng = np.random.default_rng(0)
probe = (rng.random((8, args.fp_size)) < 0.03).astype(np.float32)
with torch.no_grad():
    want = model(torch.from_numpy(probe)).numpy()
session = onnxruntime.InferenceSession(str(out_dir / "model.onnx"), providers=["CPUExecutionProvider"])
got = session.run(["logits"], {"fingerprint": probe})[0]
max_abs = float(np.abs(got - want).max())
same_top = bool((got.argmax(axis=1) == want.argmax(axis=1)).all())
assert max_abs < 1e-3 and same_top, f"ONNX differs from PyTorch: max abs {max_abs}, same top-1 {same_top}"

meta = {
    "fp_size": args.fp_size,
    "radius": args.radius,
    "n_templates": n_templates,
    "use_chirality": True,
    "onnx_vs_torch_max_abs_logit_diff": max_abs,
}
(out_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
print(json.dumps(meta))
