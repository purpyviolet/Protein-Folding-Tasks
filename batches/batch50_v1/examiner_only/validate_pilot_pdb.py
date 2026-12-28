"""Reference-free artifact checks; these are not structure-accuracy rewards."""
import argparse
import collections
import hashlib
import json
import math
import pathlib

THREE_TO_ONE = dict(zip(
    "ALA ARG ASN ASP CYS GLN GLU GLY HIS ILE LEU LYS MET PHE PRO SER THR TRP TYR VAL".split(),
    "ARNDCQEGHILKMFPSTWYV"))
SIDECHAINS = {
    "A": "CB", "R": "CB CG CD NE CZ NH1 NH2", "N": "CB CG OD1 ND2",
    "D": "CB CG OD1 OD2", "C": "CB SG", "Q": "CB CG CD OE1 NE2",
    "E": "CB CG CD OE1 OE2", "G": "", "H": "CB CG ND1 CD2 CE1 NE2",
    "I": "CB CG1 CG2 CD1", "L": "CB CG CD1 CD2", "K": "CB CG CD CE NZ",
    "M": "CB CG SD CE", "F": "CB CG CD1 CD2 CE1 CE2 CZ",
    "P": "CB CG CD", "S": "CB OG", "T": "CB OG1 CG2",
    "W": "CB CG CD1 CD2 NE1 CE2 CE3 CZ2 CZ3 CH2",
    "Y": "CB CG CD1 CD2 CE1 CE2 CZ OH", "V": "CB CG1 CG2",
}


def subtract(first, second):
    return tuple(a - b for a, b in zip(first, second))


def dot(first, second):
    return sum(a * b for a, b in zip(first, second))


def cross(first, second):
    a, b, c = first
    x, y, z = second
    return (b * z - c * y, c * x - a * z, a * y - b * x)


def dihedral(a, b, c, d):
    b0, b1, b2 = subtract(a, b), subtract(c, b), subtract(d, c)
    length = math.sqrt(dot(b1, b1)) + 1e-9
    unit = tuple(value / length for value in b1)
    v = tuple(x - dot(b0, unit) * y for x, y in zip(b0, unit))
    w = tuple(x - dot(b2, unit) * y for x, y in zip(b2, unit))
    return math.degrees(math.atan2(dot(cross(unit, v), w), dot(v, w)))


def detailed_geometry(rows):
    """Same geometric definitions as the installed upstream generic checker."""
    twisted, d_side, positive_phi, angle_outliers, flat_atoms = [], [], [], [], []
    phi_pairs = 0
    for index, (key, row) in enumerate(rows):
        atoms = row["atoms"]
        flat_atoms.extend((index, name, xyz) for name, xyz in atoms.items())
        if all(name in atoms for name in ("N", "CA", "C")):
            first = subtract(atoms["N"], atoms["CA"])
            second = subtract(atoms["C"], atoms["CA"])
            denominator = math.sqrt(dot(first, first) * dot(second, second)) + 1e-9
            angle = math.degrees(math.acos(max(-1, min(1, dot(first, second) / denominator))))
            if abs(angle - 111) > 12:
                angle_outliers.append(key)
        if row["name"] != "GLY" and all(name in atoms for name in ("N", "C", "CA", "CB")):
            if dihedral(*(atoms[name] for name in ("N", "C", "CA", "CB"))) < 0:
                d_side.append(key)
        if index:
            previous_key, previous = rows[index - 1]
            before = previous["atoms"]
            if "C" in before and all(name in atoms for name in ("N", "CA", "C")):
                if key[1] == previous_key[1] + 1:
                    phi_pairs += 1
                    phi = dihedral(before["C"], atoms["N"], atoms["CA"], atoms["C"])
                    if row["name"] != "GLY" and phi > 0:
                        positive_phi.append(key)
            if all(name in before for name in ("CA", "C")) and all(name in atoms for name in ("N", "CA")):
                omega = abs(dihedral(before["CA"], before["C"], atoms["N"], atoms["CA"]))
                if 30 <= omega < 150:
                    twisted.append(key)
    clashes = 0
    examples = []
    peptide_names = {"C", "N", "CA", "O", "CD"}
    for offset, (owner, name, xyz) in enumerate(flat_atoms):
        for other_owner, other_name, other_xyz in flat_atoms[offset + 1:]:
            if owner == other_owner:
                continue
            if abs(owner - other_owner) == 1 and {name, other_name} <= peptide_names:
                continue
            if name == other_name == "SG":
                continue
            squared = sum((a - b) ** 2 for a, b in zip(xyz, other_xyz))
            if squared < 2.2 ** 2 or (squared < 2.6 ** 2
                                      and not (name[0] in "NO" and other_name[0] in "NO")):
                clashes += 1
                if len(examples) < 8:
                    examples.append({"first_residue": rows[owner][0], "first_atom": name,
                                     "second_residue": rows[other_owner][0],
                                     "second_atom": other_name,
                                     "angstrom": round(math.sqrt(squared), 3)})
    return {
        "twisted_peptide_planes": twisted, "wrong_ca_handedness": d_side,
        "positive_phi_nongly": positive_phi, "phi_pairs_checked": phi_pairs,
        "backbone_angle_outliers": angle_outliers,
        "interresidue_overlap_pairs": clashes,
        "overlaps_per_1000_heavy_atoms": 1000 * clashes / max(1, len(flat_atoms)),
        "overlap_examples": examples,
        "definitions": "Upstream generic geometry checker definitions, independently "
                       "computed from the final PDB; not MolProbity or fold accuracy.",
    }


def validate(path, sequence, *, format_only=False):
    if not path.is_file() or not path.stat().st_size:
        return {"artifact_present": path.is_file(), "usable_atom_records": False,
                "artifact_sha256": None, "valid_submission": False,
                "accuracy_reward": None, "status": "missing_or_empty"}
    content = path.read_bytes()
    if len(content) > 2_000_000:
        raise ValueError("Unexpectedly large PDB; manual review required")
    residues = collections.OrderedDict()
    invalid, duplicates, inconsistent_names, hydrogens = [], [], [], 0
    atom_count = 0
    model_records, atoms_after_ter, seen_ter = 0, 0, False
    for number, line in enumerate(content.decode("utf-8").splitlines(), 1):
        if line.startswith("MODEL "):
            model_records += 1
        if line.startswith("TER"):
            seen_ter = True
        if not line.startswith(("ATOM  ", "HETATM")):
            continue
        if seen_ter:
            atoms_after_ter += 1
        try:
            key = (line[21:22], int(line[22:26]), line[26:27])
            name, residue = line[12:16].strip(), line[17:20].strip()
            xyz = tuple(float(line[start:start + 8]) for start in (30, 38, 46))
            if not all(math.isfinite(value) for value in xyz):
                raise ValueError("Nonfinite coordinates")
        except (ValueError, IndexError) as exc:
            invalid.append({"line": number, "error": str(exc)})
            continue
        if line[76:78].strip() == "H" or name.lstrip("0123456789").startswith("H"):
            hydrogens += 1
            continue
        row = residues.setdefault(key, {"name": residue, "atoms": {}})
        if row["name"] != residue:
            inconsistent_names.append({"line": number, "residue": key,
                                       "first_name": row["name"], "other_name": residue})
        if name in row["atoms"]:
            duplicates.append({"residue": key, "atom": name})
        row["atoms"][name] = xyz
        atom_count += 1
    observed = "".join(THREE_TO_ONE.get(row["name"], "?") for row in residues.values())
    missing, unexpected = [], []
    for index, (key, row) in enumerate(residues.items()):
        aa = THREE_TO_ONE.get(row["name"])
        expected = set(("N CA C O " + SIDECHAINS.get(aa, "")).split())
        actual = set(row["atoms"])
        absent = sorted(expected - actual)
        extra = sorted(actual - expected - ({"OXT"} if index == len(residues) - 1 else set()))
        if absent:
            missing.append({"residue": key, "atoms": absent})
        if extra:
            unexpected.append({"residue": key, "atoms": extra})
    peptide_breaks, backbone_outliers, ca = [], [], []
    rows = list(residues.items())
    complete = (observed == sequence and bool(rows) and not
                (invalid or duplicates or missing or unexpected))
    single_chain = len({key[0] for key in residues}) == 1
    numbering_matches = (len(rows) == len(sequence)
                         and all(key[1] == index and not key[2].strip()
                                 for index, (key, _) in enumerate(rows, 1)))
    single_model = model_records <= 1
    valid_submission = (complete and single_chain and numbering_matches and single_model
                        and not atoms_after_ter and not inconsistent_names)
    if format_only:
        return {"artifact_sha256": hashlib.sha256(content).hexdigest(),
                "valid_submission": valid_submission, "extended_geometry_screen_pass": None,
                "status": "format_only"}
    for index, (key, row) in enumerate(rows):
        atoms = row["atoms"]
        if "CA" in atoms:
            ca.append(atoms["CA"])
        for first, second, ideal in (("N", "CA", 1.458), ("CA", "C", 1.525),
                                      ("C", "O", 1.231)):
            if first in atoms and second in atoms:
                distance = math.dist(atoms[first], atoms[second])
                if abs(distance - ideal) > .08:
                    backbone_outliers.append({"residue": key, "bond": [first, second],
                                              "angstrom": round(distance, 3)})
        if index + 1 < len(rows):
            next_key, next_row = rows[index + 1]
            if "C" in atoms and "N" in next_row["atoms"]:
                distance = math.dist(atoms["C"], next_row["atoms"]["N"])
                if not 1.20 <= distance <= 1.46:
                    peptide_breaks.append({"after_residue": key,
                                           "angstrom": round(distance, 3)})
    centroid = [sum(point[axis] for point in ca) / len(ca) for axis in range(3)] if ca else None
    rg = math.sqrt(sum(math.dist(point, centroid) ** 2 for point in ca) / len(ca)) if ca else None
    geometry_ok = not (peptide_breaks or backbone_outliers)
    detailed = detailed_geometry(rows)
    basic_gate = (complete and not peptide_breaks and not detailed["wrong_ca_handedness"]
                  and detailed["overlaps_per_1000_heavy_atoms"] <= 10)
    geometry_screen = (basic_gate and not backbone_outliers
                       and not detailed["twisted_peptide_planes"]
                       and not detailed["backbone_angle_outliers"]
                       and len(detailed["positive_phi_nongly"]) <= .12 * max(1, detailed["phi_pairs_checked"]))
    return {
        "artifact_present": True, "usable_atom_records": bool(rows),
        "artifact_sha256": hashlib.sha256(content).hexdigest(),
        "residue_count": len(rows), "heavy_atom_records": atom_count,
        "hydrogen_records": hydrogens, "chains": sorted({key[0] for key in residues}),
        "observed_sequence": observed, "sequence_matches": observed == sequence,
        "expected_heavy_atoms_without_oxt": sum(4 + len(SIDECHAINS[aa].split()) for aa in sequence),
        "missing_atoms": missing, "unexpected_atoms": unexpected,
        "duplicate_atoms": duplicates, "invalid_atom_records": invalid,
        "full_heavy_atom_naming": complete,
        "single_chain": single_chain, "single_model": single_model,
        "model_records": model_records,
        "residue_numbering_matches_1_to_L": numbering_matches,
        "atoms_after_ter": atoms_after_ter, "inconsistent_residue_names": inconsistent_names,
        "valid_submission": valid_submission,
        "peptide_breaks": peptide_breaks, "backbone_bond_outliers": backbone_outliers,
        "ca_radius_of_gyration_angstrom": rg,
        "limited_bond_geometry_ok": geometry_ok,
        "detailed_geometry": detailed,
        "preregistered_basic_physical_gate": basic_gate,
        "extended_geometry_screen_pass": geometry_screen,
        "status": ("complete_names_limited_bonds_ok" if geometry_ok else
                   "complete_names_geometry_failed") if complete else "incomplete_artifact",
        "accuracy_reward": None, "training_ready": False,
        "interpretation": "Coverage plus generic geometry screens, not a complete "
                          "side-chain chemistry or stereochemical validation, "
                          "native-fold check, or a positive SFT label.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdb", type=pathlib.Path, required=True)
    parser.add_argument("--task", type=pathlib.Path, required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    args = parser.parse_args()
    report = validate(args.pdb, json.loads(args.task.read_text())["sequence"])
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: report.get(key) for key in
                      ("status", "residue_count", "heavy_atom_records", "sequence_matches",
                       "full_heavy_atom_naming", "limited_bond_geometry_ok", "accuracy_reward")}))
