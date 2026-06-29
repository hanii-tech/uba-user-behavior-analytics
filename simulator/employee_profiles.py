"""
simulator/employee_profiles.py
-------------------------------
Generates a fixed pool of synthetic bank employees, each with a role and a
"normal behavior fingerprint" (typical login hour, typical access count,
preferred actions). The log generator uses these fingerprints to produce
realistic normal activity, and occasionally breaks the fingerprint on
purpose to simulate insider-threat behavior.
"""

import random
from dataclasses import dataclass, field
from typing import List

from config import INSIDER_THREAT_RATIO
from config import ROLES, ACTION_TYPES, ROLE_ALLOWED_SENSITIVE_ACTIONS, SENSITIVE_ACTIONS, NUM_EMPLOYEES


@dataclass
class EmployeeProfile:
    employee_id: str
    role: str
    typical_login_hour: int        # the hour they usually start work (24h)
    typical_access_count: int      # typical number of account accesses per session
    preferred_actions: List[str]   # actions this role/person performs most often
    is_designated_insider: bool    # this employee will occasionally act anomalously
    home_ip_prefix: str = field(default="10.0")  # simulate a "usual" subnet


def _random_ip_prefix() -> str:
    return f"10.{random.randint(0, 50)}"


def generate_employee_profiles(num_employees: int = NUM_EMPLOYEES) -> List[EmployeeProfile]:
    """Create a deterministic-ish pool of employee profiles for the simulation."""
    profiles = []

    # Roughly 8% of employees are "designated insiders" who will periodically
    # exhibit anomalous behavior (this is the ground-truth label used only
    # for generating realistic anomalies, NOT shown to the ML model).
    num_insiders = max(1, int(num_employees * INSIDER_THREAT_RATIO))
    insider_indices = set(random.sample(range(num_employees), num_insiders))

    for i in range(num_employees):
        role = random.choice(ROLES)
        employee_id = f"EMP{i+1:04d}"

        # Most people start work between 9 and 11 AM. This range is chosen
        # deliberately so that +/-1 jitter in the log generator never pushes
        # a "normal" employee outside NORMAL_WORK_HOURS (9-18) -- using 8 AM
        # here previously caused -1 jitter to produce hour 7, which the
        # business rules correctly flag as after-hours, inflating the
        # after-hours rate in supposedly normal training data.
        typical_login_hour = random.choice([9, 9, 9, 10, 10, 11])

        # Typical access counts vary a bit by role
        if role in ("Teller", "Customer Service"):
            typical_access_count = random.randint(5, 12)
        elif role in ("Loan Officer", "Branch Manager"):
            typical_access_count = random.randint(3, 8)
        else:
            typical_access_count = random.randint(2, 6)

        allowed_sensitive = ROLE_ALLOWED_SENSITIVE_ACTIONS.get(role, set())
        # Exclude ALL sensitive actions here (not just this role's allowed
        # subset). The previous version only filtered out the role's allowed
        # sensitive actions, so OTHER sensitive actions the role isn't even
        # permitted to perform (e.g. 'loan_approval' for a Teller) still
        # leaked into non_sensitive_actions and got weighted 3x as a
        # "normal" action -- that was the real source of the inflated
        # sensitive-action rate in supposedly normal training data.
        non_sensitive_actions = [a for a in ACTION_TYPES if a not in SENSITIVE_ACTIONS]
        # preferred_actions is a WEIGHTED pool, not a uniform one: non-sensitive
        # actions appear many times each and each allowed-sensitive action appears
        # only once, so random.choice() picks a sensitive action rarely (roughly
        # 1 in 13 draws) even though it's "allowed" for the role.
        preferred_actions = []
        for action in random.sample(non_sensitive_actions, k=min(4, len(non_sensitive_actions))):
            preferred_actions.extend([action] * 3)
        preferred_actions.extend(list(allowed_sensitive))  # rare but still possible

        profiles.append(
            EmployeeProfile(
                employee_id=employee_id,
                role=role,
                typical_login_hour=typical_login_hour,
                typical_access_count=typical_access_count,
                preferred_actions=preferred_actions,
                is_designated_insider=(i in insider_indices),
                home_ip_prefix=_random_ip_prefix(),
            )
        )

    return profiles
