# Orbital Data Center Model

Model code and results for T. Luo, Y. Liu, and S. Moon, "Data Centers in Space: A Thermal and Energy Assessment of Orbital Computing" (manuscript under review, December 2026), University of Notre Dame. [Read the preprint](https://monsterlab.nd.edu/assets/689777/luo_data_centers_in_space_draft_2026_12_01.pdf).

The model sizes a data center with a 10 MW IT load in three orbits and compares it with a facility of the same power on the ground. It computes the radiator area, the solar array, the batteries for eclipse, the mass to orbit, and the launch cost per year.

## Files

- `space_dc_model_v6.3.py`: the model. It uses only the Python 3 standard library.
- `space_dc_results_v6.3.json`: the results file the script writes with its default inputs. The numbers in the tables and data figures of the manuscript are generated from this file.

## How to run

```
python3 space_dc_model_v6.3.py
```

The script prints a summary and writes `space_dc_results_v6.3.json` in the current folder. With the default inputs it reproduces the results file here; only the `generated` time stamp differs. The baseline inputs are set near the top of the script. Run `python3 space_dc_model_v6.3.py --help` to list the input options.

## Baseline results

| Case | Radiator area (m²) | Battery (t) | Total mass (t) |
|---|---|---|---|
| Standard LEO, 400 km | 9,252 | 143.6 | 441.8 |
| Dawn–dusk SSO, 600 km, computing paused in eclipse (SSO-A) | 9,112 | 0.8 | 212.0 |
| Dawn–dusk SSO, 600 km, continuous computing (SSO-B) | 9,112 | 41.1 | 283.9 |
| GEO | 7,883 | 89.5 | 311.2 |

## Related

An interactive calculator built on the same model: [Size an Orbital Data Center](https://tengfeiluo.github.io/orbital-data-center-sizer/).

## Contact

Tengfei Luo, University of Notre Dame, [MONSTER Lab](https://monsterlab.nd.edu).
