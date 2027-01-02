"""The system area's methods of `av_sdk.Repo`."""
from __future__ import annotations

from .. import area, contracts


class Methods:
    def edition(self) -> dict:
        return self._operate(area.SHOW_EDITION, contracts.Nothing())

    def capabilities(self) -> dict:
        return self._operate(area.CAPABILITIES, contracts.Nothing())
