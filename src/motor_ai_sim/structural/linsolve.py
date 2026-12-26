"""One sparse Cholesky factor for a symmetric positive definite matrix: PARDISO where the server has it, SciPy's SuperLU otherwise."""
from __future__ import annotations

import os
import time

import numpy as np
import scipy.sparse as sp


class NotPositive(ValueError):
    """The stiffness is singular: something can still move."""


def pardiso_available() -> bool:
    if os.environ.get("SB_NO_PARDISO") == "1":
        return False
    try:
        from motor_ai_sim.simulation.pardiso_threading_guard import pardiso_threading_is_safe
        if not pardiso_threading_is_safe():
            return False
        import pypardiso  # noqa: F401
        return True
    except Exception:                                       # noqa: BLE001 - no library, no accelerator
        return False


class Factor:
    """``Factor(A).solve(b)``; ``b`` may have several columns.  ``A`` is the full symmetric matrix."""

    def __init__(self, A: sp.spmatrix):
        t = time.time()
        A = sp.csr_matrix(A)
        self.n = A.shape[0]
        self.kind = "pardiso" if pardiso_available() else "superlu"
        if self.kind == "pardiso":
            import pypardiso
            self._a = sp.csr_matrix(sp.triu(A, format="csr"))
            self._a.sort_indices()
            self._h = pypardiso.PyPardisoSolver(mtype=2)
            self._h.set_iparm(1, 1)                         # use the values below
            self._h.set_iparm(2, 2)                         # METIS ordering
            self._h.set_iparm(8, 2)                         # two refinement steps
            self._h.set_iparm(18, -1)                       # report the size of the factor
            self._h.set_iparm(35, 0)
            self._h.set_phase(12)
            b = np.zeros((self.n, 1), order="F")
            try:
                self._h._call_pardiso(self._a, b)
            except Exception as ex:
                self.free()
                raise NotPositive(str(ex)) from ex
            self.memory_gb = max(self._h.get_iparm(15), self._h.get_iparm(16) + self._h.get_iparm(17)) / 1048576.0
        else:
            from scipy.sparse.linalg import splu
            self._lu = splu(sp.csc_matrix(A), permc_spec="MMD_AT_PLUS_A", options={"SymmetricMode": True}, diag_pivot_thresh=0.001)
            self.memory_gb = (self._lu.L.nnz + self._lu.U.nnz) * 12 / 2 ** 30
        self.seconds = time.time() - t

    def solve(self, b: np.ndarray) -> np.ndarray:
        b = np.asarray(b, float)
        one = b.ndim == 1
        B = np.asfortranarray(b.reshape(self.n, -1))
        if self.kind == "pardiso":
            self._h.set_phase(33)
            x = self._h._call_pardiso(self._a, B)
        else:
            x = self._lu.solve(np.ascontiguousarray(B))
        x = np.asarray(x).reshape(self.n, -1, order="F") if x.ndim == 1 else np.asarray(x)
        return x[:, 0].copy() if one else x

    def free(self):
        if self.kind == "pardiso" and getattr(self, "_h", None) is not None:
            try:
                self._h.free_memory(everything=True)
            except Exception:                               # noqa: BLE001
                pass
            self._h = None
