"""Chemistry tools — analysis only. No synthesis instructions, ever.
Molar-mass parser covers a practical subset; unknown symbols are
reported, never guessed.
"""
import math
import re

ELEMENTS = {
    # symbol: atomic mass (approx, standard atomic weights)
    "H": 1.008, "He": 4.003, "Li": 6.94, "Be": 9.012, "B": 10.81,
    "C": 12.011, "N": 14.007, "O": 15.999, "F": 18.998, "Ne": 20.180,
    "Na": 22.990, "Mg": 24.305, "Al": 26.982, "Si": 28.085, "P": 30.974,
    "S": 32.06, "Cl": 35.45, "Ar": 39.948, "K": 39.098, "Ca": 40.078,
    "Fe": 55.845, "Cu": 63.546, "Zn": 65.38, "Br": 79.904, "I": 126.90,
    "Ag": 107.87, "Au": 196.97, "Pb": 207.2, "Sn": 118.71, "Mn": 54.938,
    "Cr": 51.996, "Ni": 58.693, "Co": 58.933, "Ti": 47.867, "V": 50.942,
}


def element(symbol):
    if symbol not in ELEMENTS:
        return {"error": f"unknown or unsupported element: {symbol}"}
    return {"symbol": symbol, "atomic_mass": ELEMENTS[symbol]}


def molar_mass(formula):
    """Parse e.g. H2O, C6H12O6, Ca(OH)2. Parentheses supported, one level.
    Returns mass or an explicit error for unknown symbols."""
    def parse(s):
        counts, i = {}, 0
        while i < len(s):
            if s[i] == "(":
                j = s.index(")", i)
                sub, _ = parse(s[i + 1:j])
                i = j + 1
                m = re.match(r"\d+", s[i:])
                mult = int(m.group(0)) if m else 1
                if m:
                    i += len(m.group(0))
                for k, v in sub.items():
                    counts[k] = counts.get(k, 0) + v * mult
            else:
                m = re.match(r"([A-Z][a-z]?)(\d*)", s[i:])
                if not m:
                    return None, f"cannot parse at: {s[i:]}"
                sym, num = m.group(1), int(m.group(2) or 1)
                if sym not in ELEMENTS:
                    return None, f"unknown element: {sym}"
                counts[sym] = counts.get(sym, 0) + num
                i += len(m.group(0))
        return counts, None

    counts, err = parse(formula)
    if err:
        return {"error": err}
    mass = sum(ELEMENTS[k] * v for k, v in counts.items())
    return {"formula": formula, "composition": counts,
            "molar_mass_g_per_mol": round(mass, 3)}


def ph_from_h(h_conc):
    if h_conc <= 0:
        return {"error": "[H+] must be positive"}
    return {"pH": round(-math.log10(h_conc), 3)}
