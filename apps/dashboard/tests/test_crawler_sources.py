import pytest
from django.test import Client

from apps.catalog.models import Server
from apps.crawler.models import CrawlSource
from apps.dashboard.tests.test_control_layout import users  # noqa: F401


@pytest.mark.django_db
def test_admin_manages_crawler_sources_and_user_cannot(users):  # noqa: F811
    admin, user = users
    server = Server.objects.create(slug="crawl-srv", name="Crawl", edition=Server.Edition.JAVA)
    client = Client()
    client.force_login(admin)
    assert client.get("/control/crawler/").status_code == 200
    response = client.post(
        "/control/crawler/",
        {"action": "create", "server_id": server.pk, "url": "https://example.com/minecraft"},
    )
    assert response.status_code == 302
    source = CrawlSource.objects.get(server=server)
    assert source.is_approved is False
    client.post("/control/crawler/", {"action": "approve", "source_id": source.pk})
    source.refresh_from_db()
    assert source.is_approved is True
    client.post("/control/crawler/", {"action": "toggle", "source_id": source.pk})
    source.refresh_from_db()
    assert source.enabled is False
    denied = Client()
    denied.force_login(user)
    assert denied.get("/control/crawler/").status_code == 403
    denied_post = denied.post(
        "/control/crawler/", {"action": "approve", "source_id": source.pk}
    )
    assert denied_post.status_code == 403
