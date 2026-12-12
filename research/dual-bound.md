# A lower bound from direct shipments, shared trucks and hub capacities

**Verdict:** valid for the exact `C=50` model. A shortest-path suffix allowed to revisit the origin gives a valid but potentially **strictly weaker** bound. This is a mathematical check, not a measured improvement on any instance.

### Inequality and scalar minimum

Aggregate requests with the same OD first. Let `q_e` be the volume of that OD using the **one-edge path**, not its demand, and `F_e` the total flow on the edge. For `y = ceil(F_e/C)`, both `Cy ≥ F_e` and `y ≥ ceil(q_e/C)`. Multiply by `u_e ≥ 0` and `c_e − C u_e ≥ 0`, respectively, and add. This proves `c_e y ≥ u_e F_e + (c_e − C u_e)ceil(q_e/C)`. There is only one direct-volume term per directed edge. For feasible transit `T_h ≤ W_h`, adding `λ_h(T_h−W_h)` with `λ_h ≥ 0` can only lower cost. Write `g_h = f_h + λ_h`.

Let `V_k` lower-bound the cheapest non-direct path under per-unit edge costs `u` and fees `g` at internal vertices. An exact-model cost lower bound is

```
Σ_k min_q [(c_k − C u_k) ceil(q/C) + u_k q + (d_k−q) V_k] − Σ_h λ_h W_h .
```

Only `q = 0, C floor(d_k/C), d_k` need testing. Between jumps the slope is `u_k − V_k`; the ceiling coefficient is nonnegative. For negative slope only right endpoints or `d_k` matter; otherwise `q=0` is optimal. At the complete-load endpoints `q=jC` the expression is `d_k V_k + j(c_k − C V_k)`, linear in `j`, so its minimum is at the first or last such endpoint. If there is no non-direct path, use `q=d_k` without evaluating `0 × ∞`.

### Simple paths versus walks

With nonnegative charges, the **exact** `V_k` is a shortest `s→t` path after deleting just the direct arc `(s,t)`: there is a simple shortest path, and it has at least one internal vertex. To reuse an all-pairs table, use arc weights `u_ab + g_b`; `A(h,t) = dist(h,t) − g_t` charges only internal fees. Then `min_{h≠s,t}(u_sh + g_h + A(h,t))` is a **lower estimate**: any legal path splits this way, but the cheapest suffix may return through `s`. Charge `g_h` once, not again on suffix departure. Example: vertices `s,h,t`, `d=4`, `c_st=10`, `u_ht=1`, `c_ht=50`, all other `u=0`, fees and taxes zero. The only legal indirect route costs 1/unit, giving bound 4. The walk `s→h→s→t` costs zero and gives bound zero. Removing this cycle leaves the **direct** path; it is not an allowed indirect fallback. A shortlist of feasible paths, conversely, may **overestimate** `V_k` and invalidate a claimed bound.

### Improving and checking the bound

- With exact pricing (or the explicit walk relaxation), the bound is a concave minimum of affine functions of `(u,λ)`. For a minimizing assignment send `d_k−q` on its minimizing path/walk. A **supergradient** for ascent is `F_e − C ceil(q_e/C)` on each edge and `T_h − W_h` on each hub. Count arc and internal-position multiplicities of the actual walk if using relaxed pricing. Project onto `0 ≤ u_e ≤ c_e/C`, `λ_h ≥ 0`; ties allow any tied minimizer. An arbitrary underestimate of `V_k` may still certify a value but need not have this supergradient. Every evaluated feasible price vector gives a bound; ascent convergence is not needed to certify that value.
- At `u=0`, with fees omitted and uniform `λ`, this is the dual of the **fractional aggregate-transit knapsack**: each direct truck cancelled saves `c` for the first tail's volume or another `C` units. The first tail has at least the later trucks' savings per unit, so fractional selection in value-density order respects that precedence. Maximizing over the uniform tax recovers the cap-only bound on these complete graphs. Keeping nonnegative fees and allowing nonuniform prices can improve it. In column-generation terms `(u,λ)` price shared truck capacity and hub use; OD path/quantity pricing checks omitted routes. A restricted master alone is **not** a global cost certificate.
- **Fixed-point check:** parse input decimals exactly. Choose integer volume scale `H` and monetary/rate scale `M` clearing denominators; quantize proposed multipliers to rational values and check `0 ≤ C U_e ≤ c_e M`, `Λ_h ≥ 0` in integers. Use integer path weights, exact ceilings on volume integers (`C H` per truck), and sum cash in units of `1/(M H)`: the integer trip term is `H(c_k M − C U_k) ceil(q/C)`. Avoid overflow; report the rational sum or round **down**. No integrality assumption on the actual shipments is required: the analytic minimum already has grid breakpoints.
- **Tolerance is a different model.** An exact-data proof does not automatically bound checker-accepted solutions within `1e−4` volume tolerances. One conservative real-arithmetic adaptation uses lower demands `(d−ε)_+`, capacities `W+ε`, and `Yε(q)=max(0,ceil((q−ε)/C))`. Since `C Yε(F) ≥ F−ε` and `Yε(F) ≥ Yε(q)`, subtract also `ε Σ_e u_e`. Test shifted breakpoints `q=0`, `d'`, and the first/last `ε+jC` in `[0,d']`, not the original three. Lower demands are safe by trimming surplus shipments with nonnegative costs. A formal certificate for floating-point CSV evaluation would additionally need a rounding-error allowance; do not call the exact-model number a contest-score ceiling without qualification.

**Search priority:** use overloaded hub/edge prices to propose coordinated exchanges and shared feeder legs, then re-evaluate complete moves with the official integer-trip objective. Record both primal gain and bound improvement per second; a sharper bound alone earns no points. No optimization, solver run or solver edit was made for this note.
