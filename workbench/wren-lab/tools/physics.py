"""Physics tools — real, tested, stdlib+numpy/scipy only.
No claims beyond what these functions actually compute.
"""
import math

G = 9.80665  # m/s^2, standard gravity


def projectile(speed, angle_deg, height=0.0):
    """Range, flight time, max height for a projectile (no air drag).
    Returns a dict. Drag is NOT modelled — stated, not hidden."""
    th = math.radians(angle_deg)
    vx, vy = speed * math.cos(th), speed * math.sin(th)
    # time to fall from height h: solve 0 = h + vy*t - g t^2 / 2
    disc = vy * vy + 2 * G * height
    t = (vy + math.sqrt(disc)) / G if disc >= 0 else 0.0
    return {
        "range_m": round(vx * t, 4),
        "flight_time_s": round(t, 4),
        "max_height_m": round(height + vy * vy / (2 * G), 4),
        "model": "no air drag",
    }


def kinetic_energy(mass_kg, speed):
    return {"kinetic_energy_J": round(0.5 * mass_kg * speed * speed, 4)}


def potential_energy(mass_kg, height_m):
    return {"potential_energy_J": round(mass_kg * G * height_m, 4)}


def pendulum_period(length_m):
    return {"period_s": round(2 * math.pi * math.sqrt(length_m / G), 4),
            "model": "small-angle approximation"}


def ideal_gas_pressure(n_mol, volume_m3, temp_k):
    R = 8.314462618
    return {"pressure_Pa": round(n_mol * R * temp_k / volume_m3, 2)}


def beam_deflection(load_n, length_m, elastic_modulus_pa, inertia_m4):
    """Simply-supported beam, centre point load: delta = P L^3 / (48 E I)."""
    d = load_n * length_m ** 3 / (48 * elastic_modulus_pa * inertia_m4)
    return {"deflection_m": round(d, 6),
            "model": "simply-supported, centre point load, linear elastic"}
