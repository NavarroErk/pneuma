def test_login(client):
    # admin/password already created
    assert client.post("/login", data={"username": "admin", "password": "password"}).status_code == 200
    assert client.post("/login", data={"username": "admin", "password": "wrong"}).status_code == 401
    assert client.post("/login", data={"username": "nobody", "password": "x"}).status_code == 401
    
def test_logout(client):
    assert client.post("/logout").status_code == 204
    assert client.get("/entries").status_code == 401  # token no longer works

def test_setup_only_once(client):
    # the fixture already ran setup for the initial user
    res = client.post("/setup", data={"username": "attacker", "password": "pass"})
    assert res.status_code == 409

def test_register(client):
    assert client.post("/register", data={"username": "bob", "password": "pass"}).status_code == 200
    assert client.post("/register", data={"username": "bob", "password": "pass"}).status_code == 409

def test_register_blocked_when_signups_off(client):
    client.put("/app-settings", data={"key": "signups_enabled", "value": 0})
    assert client.post("/register", data={"username": "bob", "password": "pass"}).status_code == 403

def test_admin_can_change_settings(client):
    assert client.put("/app-settings", data={"key": "max_text_length", "value": 10}).status_code == 204
    assert client.get("/config").json()["max_text_length"] == 10

def test_bad_settings_are_rejected(client):
    assert client.put("/app-settings", data={"key": "nope", "value": 1}).status_code == 422
    assert client.put("/app-settings", data={"key": "signups_enabled", "value": 2}).status_code == 422
    assert client.put("/app-settings", data={"key": "default_ttl_minutes", "value": 121}).status_code == 422  # above max

def test_user_cannot_change_settings(client):
    token = client.post("/register", data={"username": "bob", "password": "pass"}).json()["token"]
    res = client.put("/app-settings", data={"key": "signups_enabled", "value": 0}, headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 403
def test_me(client):
    assert client.get("/me").json() == {"username": "admin", "role": "admin"}

def test_change_password(client):
    data = {"current_password": "password", "new_password": "newpass"}
    assert client.put("/me/password", data=data).status_code == 204
    assert client.post("/login", data={"username": "admin", "password": "newpass"}).status_code == 200

def test_change_password_wrong_current(client):
    data = {"current_password": "wrong", "new_password": "newpass"}
    assert client.put("/me/password", data=data).status_code == 403
