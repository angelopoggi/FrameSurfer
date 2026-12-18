from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from .models import Provider


class SecurityTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            "owner", password="fixture-only", is_staff=True
        )

    def test_protected_routes(self):
        for path in ("tv/", "tv/add/", "api_service/", "photos/"):
            response = self.client.get("/surfer/" + path, secure=True)
            self.assertTrue(response.url.startswith("/login/"))
        self.client.force_login(get_user_model().objects.create_user("visitor"))
        self.assertEqual(self.client.get("/surfer/tv/", secure=True).status_code, 302)

    def test_staff_pages(self):
        self.client.force_login(self.staff)
        for path in ("tv/", "tv/add/", "api_service/", "photos/"):
            self.assertEqual(self.client.get("/surfer/" + path, secure=True).status_code, 200)


    def test_login_and_logout(self):
        response = self.client.post("/login/", {"username": "owner",
                                    "password": "fixture-only"}, secure=True)
        self.assertEqual(response.url, "/surfer/tv/")
        self.assertTrue(response.cookies["sessionid"]["secure"])
        self.assertEqual(self.client.get("/logout/", secure=True).status_code, 405)
        self.assertEqual(self.client.post("/logout/", secure=True).status_code, 302)

    def test_csrf_and_credentials(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.staff)
        path = "/surfer/tv/add/"
        self.assertEqual(client.post(path, secure=True).status_code, 403)
        self.assertFalse(hasattr(Provider, "oauth_token"))

    def test_lockout(self):
        for _ in range(5):
            self.client.post("/login/", {"username": "owner", "password": "bad"}, secure=True)
        response = self.client.post("/login/", {"username": "owner",
                                    "password": "fixture-only"}, secure=True)
        self.assertEqual(response.status_code, 429)
