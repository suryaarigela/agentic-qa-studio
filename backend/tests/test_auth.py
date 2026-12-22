"""Dashboard login (session cookies) and API rate limits."""
import httpx
from fastapi import FastAPI

from app.api.routes import router
from app.config import Settings
from app.core.auth import GuardMiddleware, RateLimiter, Sessions


def _app(password: str | None, runs_limit: int = 100) -> FastAPI:
    app = FastAPI()
    app.state.sessions = Sessions(password, hours=1)
    app.state.limiter = RateLimiter()
    app.state.settings = Settings(rate_limit_logins=3)
    app.state.runs = type("Runs", (), {"active": lambda self: 0})()
    app.add_middleware(GuardMiddleware, sessions=app.state.sessions, limiter=app.state.limiter,
                       limits={"runs": runs_limit, "uploads": 100})
    app.include_router(router)

    @app.get("/api/ping")
    async def ping():
        return {"ok": True}

    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def test_session_tokens_are_signed_and_expire():
    s = Sessions("pw", hours=1)
    token = s.issue(now=1000)
    assert s.valid(token, now=1001) and not s.valid(token, now=1000 + 3601)
    expiry, sig = token.split(".")
    assert not s.valid(f"{int(expiry) + 999}.{sig}", now=1001)      # tampered expiry
    assert not Sessions("pw", hours=1).valid(token, now=1001)        # signed by another process's key
    assert not s.valid(None) and not s.valid("garbage")


def test_rate_limiter_window():
    rl = RateLimiter()
    assert [rl.allow("runs", "ip", 2, now=t) for t in (0, 1)] == [0, 0]
    assert rl.allow("runs", "ip", 2, now=2) > 0          # third in the same minute is refused
    assert rl.allow("runs", "other-ip", 2, now=2) == 0   # per client
    assert rl.allow("runs", "ip", 2, now=61) == 0        # window slid


async def test_login_off_means_open_api():
    async with _client(_app(None)) as c:
        assert (await c.get("/api/ping")).status_code == 200
        assert (await c.get("/api/auth/status")).json() == {"required": False, "authenticated": True}


async def test_login_flow_protects_api_and_limits_failed_attempts():
    async with _client(_app("s3cret")) as c:
        assert (await c.get("/api/ping")).status_code == 401
        assert (await c.get("/api/health")).status_code != 401   # health stays open for probes
        assert (await c.get("/api/auth/status")).json() == {"required": True, "authenticated": False}
        assert (await c.post("/api/auth/login", json={"password": "nope"})).status_code == 401
        ok = await c.post("/api/auth/login", json={"password": "s3cret"})
        assert ok.status_code == 200
        cookie = ok.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/api" in cookie
        assert (await c.get("/api/ping")).status_code == 200
        assert (await c.get("/api/auth/status")).json()["authenticated"] is True
        await c.post("/api/auth/logout")
        c.cookies.clear()
        assert (await c.get("/api/ping")).status_code == 401
        codes = [(await c.post("/api/auth/login", json={"password": "x"})).status_code for _ in range(4)]
        assert codes[-1] == 429


async def test_run_creation_is_rate_limited_before_reaching_the_route():
    async with _client(_app(None, runs_limit=2)) as c:
        codes = [(await c.post("/api/runs", json={})).status_code for _ in range(3)]
        # the first two reach the route (which fails without a backend); the third is refused
        assert codes[2] == 429 and 429 not in codes[:2]
