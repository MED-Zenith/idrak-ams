"""
src/reinmann/experiments/bsd_ec_benchmark.py — Real Elliptic Curve Numerical Benchmark Kit.

Pure-stdlib exact arithmetic over `ℚ` (Silverman Weierstrass group law, naive &
dyadic Néron–Tate canonical height approximations, Frobenius traces a_p, Dirichlet
coefficients a_n) on verified Cremona/LMFDB benchmark elliptic curves of ranks 0, 1, 2, 3.

Pre-imported into `BSDIdeaLab`'s Python scratchpad so `rank >= 2` hypotheses are tested
against real curves (`11a1`, `37a1`, `43a1`, `389a1`, `5077a1`) rather than toy matrices.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Iterable

PointQ = tuple[Fraction, Fraction] | None

__all__ = [
    "PointQ",
    "EllipticCurveQ",
    "BENCHMARK_CURVES",
    "get_curve",
    "matrix_det",
    "build_scratchpad_preamble",
]


def _legendre(a: int, p: int) -> int:
    """Legendre symbol (a / p) for odd prime p, returning -1, 0, or 1."""
    r = pow(a % p, (p - 1) // 2, p)
    return -1 if r == p - 1 else r


def matrix_det(mat: list[list[float]]) -> float:
    """Computes determinant via Gaussian elimination with partial pivoting."""
    n = len(mat)
    if n == 0:
        return 1.0
    a = [[float(v) for v in row] for row in mat]
    sign = 1.0
    det = 1.0
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) < 1e-15:
            return 0.0
        if piv != col:
            a[col], a[piv] = a[piv], a[col]
            sign = -sign
        pv = a[col][col]
        det *= pv
        for r in range(col + 1, n):
            factor = a[r][col] / pv
            if factor != 0.0:
                for c in range(col, n):
                    a[r][c] -= factor * a[col][c]
    return sign * det


@dataclass(frozen=True)
class EllipticCurveQ:
    """Rational Weierstrass elliptic curve y^2 + a1*x*y + a3*y = x^3 + a2*x^2 + a4*x + a6."""

    label: str
    ainvs: tuple[int, int, int, int, int]
    conductor: int
    rank: int
    analytic_order: int
    torsion_order: int
    root_number: int
    generators: tuple[tuple[int, int], ...]
    leading_l_taylor: float | None = None

    def point(self, x: int | Fraction, y: int | Fraction) -> PointQ:
        """Converts integer/Fraction coordinates into a normalized Fraction point."""
        return (Fraction(x), Fraction(y))

    def generator_points(self) -> list[PointQ]:
        """Returns the curve's known independent Mordell–Weil generators as Fraction points."""
        return [(Fraction(x), Fraction(y)) for x, y in self.generators]

    @property
    def gens(self) -> list[PointQ]:
        """Alias for `generator_points()` matching SageMath/LLM convention (`E.gens`)."""
        return self.generator_points()

    def is_on_curve(self, P: PointQ | tuple[int, int]) -> bool:
        """Checks whether P satisfies the Weierstrass equation (None is the point at infinity)."""
        if P is None:
            return True
        a1, a2, a3, a4, a6 = self.ainvs
        x, y = Fraction(P[0]), Fraction(P[1])
        lhs = y * y + a1 * x * y + a3 * y
        rhs = x * x * x + a2 * x * x + a4 * x + a6
        return lhs == rhs

    def neg(self, P: PointQ) -> PointQ:
        """Group inverse -P."""
        if P is None:
            return None
        a1, _, a3, _, _ = self.ainvs
        x, y = Fraction(P[0]), Fraction(P[1])
        return (x, -y - a1 * x - a3)

    def add(self, P: PointQ, Q: PointQ) -> PointQ:
        """Exact Weierstrass group law P + Q over Q."""
        if P is None:
            return Q
        if Q is None:
            return P
        a1, a2, a3, a4, a6 = self.ainvs
        x1, y1 = Fraction(P[0]), Fraction(P[1])
        x2, y2 = Fraction(Q[0]), Fraction(Q[1])
        if x1 == x2:
            if y1 + y2 + a1 * x2 + a3 == 0:
                return None
            denom = 2 * y1 + a1 * x1 + a3
            if denom == 0:
                return None
            lam = (3 * x1 * x1 + 2 * a2 * x1 + a4 - a1 * y1) / denom
            nu = (-x1 * x1 * x1 + a4 * x1 + 2 * a6 - a3 * y1) / denom
        else:
            lam = (y2 - y1) / (x2 - x1)
            nu = (y1 * x2 - y2 * x1) / (x2 - x1)
        x3 = lam * lam + a1 * lam - a2 - x1 - x2
        y3 = -(lam + a1) * x3 - nu - a3
        return (x3, y3)

    def mul(self, n: int, P: PointQ) -> PointQ:
        """Scalar multiplication [n]P by binary double-and-add."""
        if n == 0 or P is None:
            return None
        if n < 0:
            return self.mul(-n, self.neg(P))
        acc: PointQ = None
        base: PointQ = (Fraction(P[0]), Fraction(P[1]))
        k = n
        while k > 0:
            if k & 1:
                acc = self.add(acc, base)
            k >>= 1
            if k > 0:
                base = self.add(base, base)
        return acc

    def naive_height(self, P: PointQ) -> float:
        """Logarithmic naive Weil height h(x(P)) = log max(|num|, |den|)."""
        if P is None:
            return 0.0
        x = Fraction(P[0])
        m = max(abs(x.numerator), abs(x.denominator))
        return math.log(max(1, m))

    def canonical_height_approx(self, P: PointQ, steps: int = 3) -> float:
        """Dyadic Tate approximation 2^(-2*steps) * h([2^steps]P) >= 0."""
        if P is None:
            return 0.0
        k = 1 << max(0, int(steps))
        Q = self.mul(k, P)
        return self.naive_height(Q) / float(k * k)

    def height_pairing_approx(self, P: PointQ, Q: PointQ, steps: int = 3) -> float:
        """Symmetric bilinear height pairing 0.5 * (h(P+Q) - h(P) - h(Q))."""
        h_pq = self.canonical_height_approx(self.add(P, Q), steps=steps)
        h_p = self.canonical_height_approx(P, steps=steps)
        h_q = self.canonical_height_approx(Q, steps=steps)
        return 0.5 * (h_pq - h_p - h_q)

    def regulator_matrix(
        self,
        points: Iterable[PointQ] | None = None,
        steps: int = 3,
    ) -> list[list[float]]:
        """Computes the Néron–Tate height pairing Gram matrix on `points` (defaults to generators)."""
        pts = list(points) if points is not None else self.generator_points()
        m = len(pts)
        mat = [[0.0] * m for _ in range(m)]
        for i in range(m):
            for j in range(i, m):
                val = self.height_pairing_approx(pts[i], pts[j], steps=steps)
                mat[i][j] = val
                mat[j][i] = val
        return mat

    def ap(self, p: int) -> int:
        """Exact Frobenius trace a_p = p + 1 - #E(F_p) for a prime p (good or bad)."""
        a1, a2, a3, a4, a6 = self.ainvs
        if p == 2:
            cnt = 1
            for x in (0, 1):
                rhs = (x * x * x + a2 * x * x + a4 * x + a6) % 2
                for y in (0, 1):
                    lhs = (y * y + a1 * x * y + a3 * y) % 2
                    if lhs == rhs:
                        cnt += 1
            return 3 - cnt
        s = 0
        for x in range(p):
            b = (a1 * x + a3) % p
            rhs = (x * x * x + a2 * x * x + a4 * x + a6) % p
            disc = (b * b + 4 * rhs) % p
            if disc != 0:
                s += _legendre(disc, p)
        return -s

    def an_series(self, limit: int = 50) -> list[int]:
        """Returns 1-indexed Dirichlet coefficients [0, a_1, ..., a_limit] of L(E, s)."""
        nmax = max(1, int(limit))
        a = [0] * (nmax + 1)
        a[1] = 1
        spf = list(range(nmax + 1))
        for i in range(2, int(nmax**0.5) + 1):
            if spf[i] == i:
                for j in range(i * i, nmax + 1, i):
                    if spf[j] == j:
                        spf[j] = i
        ap_cache: dict[int, int] = {}
        for n in range(2, nmax + 1):
            p = spf[n]
            if p == n:
                ap_cache[p] = self.ap(p)
                a[n] = ap_cache[p]
                continue
            q = n // p
            if q % p != 0:
                # Coprime split n = p * q
                pk = p
                rem = q
                while rem % p == 0:
                    pk *= p
                    rem //= p
                a[n] = a[pk] * a[rem] if rem > 1 else a[pk]
            else:
                # Pure prime power p^k (or split off p^k vs rest)
                pk = p
                rem = q
                while rem % p == 0:
                    pk *= p
                    rem //= p
                if rem > 1:
                    a[n] = a[pk] * a[rem]
                else:
                    chi = 0 if (self.conductor % p == 0) else 1
                    a[n] = ap_cache[p] * a[n // p] - chi * p * a[n // (p * p)]
        return a


BENCHMARK_CURVES: dict[str, EllipticCurveQ] = {
    "11a1": EllipticCurveQ(
        label="11a1",
        ainvs=(0, -1, 1, -10, -20),
        conductor=11,
        rank=0,
        analytic_order=0,
        torsion_order=5,
        root_number=1,
        generators=(),
        leading_l_taylor=0.2538418608559107,
    ),
    "37a1": EllipticCurveQ(
        label="37a1",
        ainvs=(0, 0, 1, -1, 0),
        conductor=37,
        rank=1,
        analytic_order=1,
        torsion_order=1,
        root_number=-1,
        generators=((0, 0),),
        leading_l_taylor=0.3059997738340523,
    ),
    "43a1": EllipticCurveQ(
        label="43a1",
        ainvs=(0, 1, 1, 0, 0),
        conductor=43,
        rank=1,
        analytic_order=1,
        torsion_order=1,
        root_number=-1,
        generators=((0, 0),),
        leading_l_taylor=0.3435239746184783,
    ),
    "389a1": EllipticCurveQ(
        label="389a1",
        ainvs=(0, 1, 1, -2, 0),
        conductor=389,
        rank=2,
        analytic_order=2,
        torsion_order=1,
        root_number=1,
        generators=((-1, 1), (0, 0)),
        leading_l_taylor=0.7593165002884267,
    ),
    "433a1": EllipticCurveQ(
        label="433a1",
        ainvs=(1, 0, 0, 0, 1),
        conductor=433,
        rank=2,
        analytic_order=2,
        torsion_order=1,
        root_number=1,
        generators=((0, 1), (-1, 1)),
        leading_l_taylor=None,
    ),
    "5077a1": EllipticCurveQ(
        label="5077a1",
        ainvs=(0, 0, 1, -7, 6),
        conductor=5077,
        rank=3,
        analytic_order=3,
        torsion_order=1,
        root_number=-1,
        generators=((0, 2), (1, 0), (2, 0)),
        leading_l_taylor=1.7318499001193005,
    ),
    "234446a1": EllipticCurveQ(
        label="234446a1",
        ainvs=(1, -1, 0, -79, 289),
        conductor=234446,
        rank=4,
        analytic_order=4,
        torsion_order=1,
        root_number=1,
        generators=((-10, 7), (-9, 19), (-8, 23), (-7, 25)),
        leading_l_taylor=None,
    ),
}


def get_curve(label: str) -> EllipticCurveQ:
    """Fetches a verified Cremona benchmark curve ('11a1', '37a1', '43a1', '389a1', '433a1', '5077a1', '234446a1')."""
    key = str(label or "").strip()
    if key not in BENCHMARK_CURVES:
        raise KeyError(f"Unknown benchmark curve {label!r}; available: {sorted(BENCHMARK_CURVES)}")
    return BENCHMARK_CURVES[key]


def build_scratchpad_preamble() -> str:
    """Returns a sys.path-safe import preamble prepended to BSDIdeaLab Python tests."""
    src_dir = str(Path(__file__).resolve().parents[2])
    return (
        "import sys as _sys\n"
        f"_src = {src_dir!r}\n"
        "if _src not in _sys.path:\n"
        "    _sys.path.insert(0, _src)\n"
        "from reinmann.experiments.bsd_ec_benchmark import BENCHMARK_CURVES, EllipticCurveQ, get_curve, matrix_det\n\n"
    )
