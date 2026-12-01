"""Assignment planner: re-exported from the shared module.

The planner is pure and stdlib-only; the desktop client uses the same code for a
Nextcloud project (which has no server to plan on), so it lives in
``online_shared.assign``.
"""

from online_shared.assign import plan_assignment

__all__ = ["plan_assignment"]
