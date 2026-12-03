"""Agent implementations. Importing this package registers every handler and proposal kind."""
from app.agents.impl import assistant  # noqa: F401
from app.agents.impl import reporting  # noqa: F401
from app.agents.impl import ops_client  # noqa: F401
from app.agents.impl import ops_bank  # noqa: F401
from app.agents.impl import bank_admin  # noqa: F401
from app.agents.impl import ops_admin  # noqa: F401
from app.agents.impl import pricing_admin  # noqa: F401
from app.agents.impl import engage_admin  # noqa: F401
from app.agents.impl import privacy_admin  # noqa: F401
from app.agents.impl import change_risk  # noqa: F401
