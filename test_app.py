import re, tempfile, threading, unittest
from pathlib import Path
import os
os.environ["ADMIN_PASSWORD"] = "test-admin-pass"
from app import create_app, connect


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.app = create_app(self.path)
        self.admin = self.app.test_client()
        self.post(self.admin, "/admin/login", username="admin", password="test-admin-pass")
        self.post(self.admin, "/admin/products/new", name="Pen", price="10.50", stock="3", description="blue ink")

    def tearDown(self):
        self.tmp.cleanup()

    def post(self, c, url, **data):
        c.get("/login")  # makes sure a CSRF token exists
        with c.session_transaction() as s:
            data["csrf"] = s["csrf"]
        return c.post(url, data=data, follow_redirects=True)

    def customer(self, email):
        c = self.app.test_client()
        self.post(c, "/register", name=email.split("@")[0], email=email, password="password123")
        return c

    def sql(self, q):
        con = connect(self.path)
        try:
            return con.execute(q).fetchone()[0]
        finally:
            con.close()

    def buy_form(self, c):
        html = c.get("/cart").get_data(as_text=True)
        return dict(ship_name="Asha", ship_phone="9876543210", ship_address="12 MG Road",
                    ship_city="Hyderabad", ship_state="Telangana", ship_pin="500001",
                    token=re.search(r'name="token" value="(\w+)"', html)[1],
                    total=re.search(r'name="total" value="(\d+)"', html)[1])

    def test_purchase_updates_stock_and_admin(self):
        c = self.customer("asha@example.com")
        self.assertIn("Pen", c.get("/?q=ink").get_data(as_text=True))
        self.assertIn("No products match", c.get("/?q=%25").get_data(as_text=True))
        self.post(c, "/cart/add/1", qty=2)
        form = self.buy_form(c)
        self.post(c, "/checkout", **form)
        self.assertEqual(self.sql("SELECT stock FROM products"), 1)
        self.assertIn("21.00", self.admin.get("/admin").get_data(as_text=True))
        self.assertIn("asha", self.admin.get("/admin/orders").get_data(as_text=True))
        self.assertIn("Pen", self.admin.get("/admin/orders/1").get_data(as_text=True))
        self.assertIn("Pen", c.get("/history").get_data(as_text=True))
        for url in ("/admin/customers", "/admin/customers/1", "/admin/products", "/admin/password"):
            self.assertEqual(self.admin.get(url).status_code, 200, url)

    def test_cannot_oversell(self):
        a, b = self.customer("a@x.com"), self.customer("b@x.com")
        self.post(a, "/cart/add/1", qty=2)
        self.post(b, "/cart/add/1", qty=2)
        forms = [(a, self.buy_form(a)), (b, self.buy_form(b))]
        threads = [threading.Thread(target=self.post, args=(c, "/checkout"), kwargs=f) for c, f in forms]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(self.sql("SELECT stock FROM products"), 1)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM orders"), 1)

    def test_price_change_is_not_charged_silently(self):
        c = self.customer("a@x.com")
        self.post(c, "/cart/add/1", qty=1)
        form = self.buy_form(c)
        self.post(self.admin, "/admin/products/1/edit", name="Pen", price="99", stock="3", old_stock="3")
        self.post(c, "/checkout", **form)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM orders"), 0)

    def test_stale_edit_and_delete_keep_history(self):
        c = self.customer("a@x.com")
        self.post(c, "/cart/add/1", qty=1)
        self.post(c, "/checkout", **self.buy_form(c))
        self.post(self.admin, "/admin/products/1/edit", name="Pen", price="10.50", stock="3", old_stock="3")
        self.assertEqual(self.sql("SELECT stock FROM products"), 2)
        self.post(self.admin, "/admin/products/1/delete")
        self.assertNotIn("blue ink", c.get("/").get_data(as_text=True))
        self.assertIn("Pen", c.get("/history").get_data(as_text=True))
        self.assertEqual(self.sql("SELECT SUM(total) FROM orders"), 1050)

    def test_delivery_details(self):
        c = self.customer("a@x.com")
        self.post(c, "/cart/add/1", qty=1)
        form = self.buy_form(c)
        self.post(c, "/checkout", **{**form, "ship_address": ""})
        self.post(c, "/checkout", **{**form, "ship_pin": "12"})
        self.assertEqual(self.sql("SELECT COUNT(*) FROM orders"), 0)
        self.post(c, "/checkout", **form)
        for page in (c.get("/history"), self.admin.get("/admin/orders/1"), self.admin.get("/admin/customers/1")):
            self.assertIn("12 MG Road", page.get_data(as_text=True))

    def test_access_control(self):
        c = self.customer("a@x.com")
        self.assertEqual(c.get("/admin").status_code, 302)
        self.assertEqual(c.get("/admin/customers").status_code, 302)
        self.assertEqual(c.post("/cart/add/1").status_code, 400)  # no CSRF token


if __name__ == "__main__":
    unittest.main()
