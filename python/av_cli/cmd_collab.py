"""The 1.16 name of `av comment`, `av alerts`, `av page` and `av policy company`; they live in the areas
`governance` and `evaluation`."""
from av_areas.evaluation.command.company import company
from av_areas.governance.command.alerts import alerts
from av_areas.governance.command.comment import comment
from av_areas.governance.command.page import page

__all__ = ["alerts", "comment", "company", "page"]
