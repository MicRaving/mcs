"""``GET /api/filter/levels``: the values of one field, for the paper list.

``source=own&coder=<tag>`` counts only that coder's codings (Blind mode);
otherwise the reference coding is counted.  Read-only.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

import field_index

bp = Blueprint("filter", __name__)


@bp.get("/api/filter/levels")
def api_filter_levels():
    field = (request.args.get("field") or "").strip()
    if not field:
        return jsonify({"ok": False, "error": "field is required"}), 400
    coder = (request.args.get("coder") or "").strip()
    own = request.args.get("source") == "own"
    if own and not coder:
        return jsonify({"ok": False, "error": "choose a coder name first"}), 400
    return jsonify(field_index.levels(field, request.args.get("kind") or "study",
                                      "own" if own else "reference", coder if own else ""))
