"""One step of reasoning, checked twice: a solver looks for a counterexample, a proof kernel confirms the result.
It is about the premises as they are written down, never about whether they are true."""

from .session import current


def verify(variables, premises, goal, model=None):
    if set(current().executables) != {'lean', 'z3'}:
        return {
            'ok': False,
            'status': 'proof_tools_unavailable',
            'lean': False,
            'proves_source_facts': False,
            'required': 'Configure both --lean and --z3 with trusted absolute executable paths.',
        }
    from . import formal_logic as formal

    if not isinstance(premises, list) or len(premises) > 64:
        raise ValueError("bad_premises")
    if model:
        from .formal_domain import Model

        lang = Model(variables or {}, model)
    else:
        lang = formal.Language(variables)
    pre = [lang.prop(v) for v in premises]
    target = lang.prop(goal)
    if model:
        pre = lang.axioms + pre
    z = formal.smt(lang, pre, target)
    if model:
        lang.record(premises, goal, z)
    result = {k: v for k, v in z.items() if k in ("checks", "status", "example", "counterexample")}
    if model:
        result.update(reading=lang.describe(), names=z.get("legend"))
    result.update(lean=False, proves_source_facts=False)
    if z["status"] in ("open", "refuted", "entailed"):
        proof = formal.kernel(lang, [(pre, target, z)])
        result["lean"] = proof["ok"]
        if not result["lean"]:
            result["status"] = "proof_check_failed"
    return result
