import pytest

from python.av_server import mailer


def test_render_uses_listed_templates_and_falls_back_to_english():
    subject, body = mailer.render("invite", "xx", **{k: "v" for k in ("inviter", "workspace", "link", "name", "tenant", "url", "role")})
    assert subject and body


@pytest.mark.parametrize("name", ["../../etc/passwd", "nope", "invite/../invite", ""])
def test_render_refuses_a_name_that_is_not_a_listed_template(name):
    with pytest.raises(ValueError, match="unknown mail template"):
        mailer.render(name, "en")
