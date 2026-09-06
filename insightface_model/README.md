# insightface_model/

Model packs live here, in `models/<pack name>/`. When this folder contains a
`models/` directory, `FaceService` passes it to InsightFace as `root=`, so the
app loads the pack from the project instead of `~/.insightface` — nothing is
downloaded at sign-in time, and the app works with no internet access.

## Getting a pack

```bash
python verify/download_model.py buffalo_sc     # 16 MB
python verify/download_model.py buffalo_l      # 326 MB, most accurate
python verify/download_model.py --list         # what is installed
```

Or unzip one by hand so it ends up like this:

```
insightface_model/
└── models/
    ├── buffalo_sc/
    │   ├── det_500m.onnx      detection
    │   └── w600k_mbf.onnx     recognition (512-d)
    └── buffalo_l/
        ├── det_10g.onnx
        ├── w600k_r50.onnx     recognition (512-d)
        ├── 1k3d68.onnx        3D landmarks -> direct head pose
        ├── 2d106det.onnx
        └── genderage.onnx
```

Already have a pack from another project? Copy the folder in — it is the same
format.

## Which one

| | size | detector | recogniser | head pose |
|---|---|---|---|---|
| `buffalo_sc` | 16 MB | SCRFD-500MF | MBF@WebFace600K | estimated from 5 keypoints |
| `buffalo_l` | 326 MB | SCRFD-10GF | ResNet50@WebFace600K | measured from 3D landmarks |

Both output **512-dimension** embeddings, so the database format and the
distance maths are identical and you can switch without a schema change.
Accuracy differs — re-measure your threshold after switching:

```bash
python verify/tune_threshold.py samples/
```

## Licence

The InsightFace pretrained models are published **for non-commercial research
purposes only**. Read the upstream terms before using them in a commercial
product. Nothing in this folder is committed to git by default — see
`.gitignore` — partly for size and partly for that reason.
