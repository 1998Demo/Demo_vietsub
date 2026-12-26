from __future__ import annotations

import datetime
import hashlib
import os
import platform
import secrets
import sqlite3
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ==============================================================================
# 7 GÓI BẢN QUYỀN THƯƠNG MẠI DEMO98 VIETSUB PRO
# ==============================================================================
LICENSE_PLANS: dict[str, dict[str, Any]] = {
    "trial_3d": {"name": "Dùng thử 3 ngày", "days": 3, "max_devices": 1},
    "plan_7d": {"name": "Gói 7 ngày", "days": 7, "max_devices": 1},
    "plan_30d": {"name": "Gói 30 ngày (Pro)", "days": 30, "max_devices": 2},
    "plan_90d": {"name": "Gói 90 ngày (Pro)", "days": 90, "max_devices": 2},
    "plan_180d": {"name": "Gói 180 ngày (Studio)", "days": 180, "max_devices": 3},
    "plan_365d": {"name": "Gói 365 ngày (Studio)", "days": 365, "max_devices": 3},
    "lifetime": {"name": "Vĩnh viễn (Lifetime)", "days": 36500, "max_devices": 5},
}


def compute_device_fingerprint() -> str:
    """Tạo mã định danh thiết bị ổn định (không chứa thông tin nhạy cảm)."""
    raw = f"{platform.node()}|{platform.system()}|{platform.machine()}|{uuid.getnode()}"
    return "DEV-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16].upper()


def mask_license_key(key: str) -> str:
    k = (key or "").strip().upper()
    if not k:
        return "Chưa kích hoạt"
    parts = k.split("-")
    if len(parts) >= 4:
        return f"{parts[0]}-{parts[1]}-••••-{parts[-1]}"
    return k[:4] + "••••" + k[-4:] if len(k) > 8 else "••••"


def _hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(val: str) -> datetime.datetime:
    return datetime.datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


@dataclass
class LicenseStatusSnapshot:
    signed_in: bool = False
    customer_id: str = ""
    full_name: str = "Khách (Chưa đăng nhập)"
    email: str = ""
    plan_id: str = ""
    plan_name: str = "Chưa kích hoạt"
    verified: bool = False
    masked_key: str = "Chưa kích hoạt"
    activated_at: str = ""
    expires_at: str = ""
    is_lifetime: bool = False
    is_expired: bool = True
    is_locked: bool = False
    remaining_seconds: int = 0
    total_seconds: int = 1
    devices_used: int = 0
    max_devices: int = 1
    reminder_level: str = ""  # "" | "7d" | "3d" | "24h" | "1h" | "expired"

    @property
    def progress_pct(self) -> float:
        if self.is_lifetime and not self.is_expired:
            return 100.0
        if self.is_expired or self.total_seconds <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.remaining_seconds / self.total_seconds) * 100.0))

    @property
    def countdown_text(self) -> str:
        if not self.signed_in or not self.plan_id:
            return "Chưa kích hoạt bản quyền"
        if self.is_locked:
            return "Tài khoản đang bị tạm khóa"
        if self.is_lifetime:
            return "Bản quyền vĩnh viễn"
        if self.is_expired or self.remaining_seconds <= 0:
            return "Đã hết hạn — Vui lòng gia hạn"
        secs = self.remaining_seconds
        days = secs // 86400
        hours = (secs % 86400) // 3600
        mins = (secs % 3600) // 60
        return f"Còn {days:02d} ngày {hours:02d} giờ {mins:02d} phút"


class LicenseManager:
    """Quản lý Tài khoản khách hàng & Bản quyền thương mại (SQLite cục bộ đồng bộ schema Supabase PostgreSQL)."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path or "data/licensing.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.device_id = compute_device_fingerprint()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=4.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 3000")
            conn.execute("PRAGMA journal_mode = WAL")
        except Exception:
            pass
        return conn

    def verify_account_and_license(
        self,
        *,
        server_verify_url: str = "",
        connect_timeout: float = 3.0,
        read_timeout: float = 5.0,
        max_retries: int = 1,
        cancel_event: Any | None = None,
        on_waiting_server: Any | None = None,
    ) -> dict[str, Any]:
        """Xác minh tài khoản & bản quyền an toàn ở luồng nền (§IV):
        - Luôn đọc trạng thái hợp lệ từ cơ sở dữ liệu bản quyền (KHÔNG bỏ qua hay tự cấp đăng nhập).
        - Nếu có máy chủ xác thực từ xa (server_verify_url), dùng timeout rõ ràng + retry giới hạn cho lỗi mạng tạm thời,
          KHÔNG retry lỗi sai tài khoản / hết hạn / khóa tài khoản, và hỗ trợ hủy an toàn.
        """
        import time

        t0 = time.perf_counter()
        snap = self.get_current_status()
        result: dict[str, Any] = {
            "ok": True,
            "state": "local_guest",  # verified | expired | locked | local_guest | timeout | offline | error
            "snapshot": snap,
            "badge": "Chế độ cục bộ",
            "detail": "Chưa đăng nhập tài khoản — chế độ cục bộ.",
            "network_latency_ms": None,
            "can_proceed": True,
            "error": "",
        }

        if snap.signed_in and snap.is_locked:
            result.update(
                ok=False,
                state="locked",
                badge="Tài khoản tạm khóa",
                detail="Tài khoản đang bị tạm khóa. Vui lòng liên hệ hỗ trợ Demo98.",
                can_proceed=False,
                error="Tài khoản đang bị tạm khóa.",
            )
            return result

        if snap.signed_in and snap.is_expired and snap.plan_id:
            result.update(
                ok=True,
                state="expired",
                badge="Bản quyền hết hạn",
                detail=f"{snap.plan_name} đã hết hạn — Vui lòng gia hạn trong mục Tài khoản.",
                can_proceed=True,
            )
        elif snap.signed_in and snap.verified:
            result.update(
                ok=True,
                state="verified",
                badge=f"{snap.plan_name} · Đã xác minh",
                detail=f"{snap.full_name} · {snap.plan_name} ({snap.countdown_text})",
                can_proceed=True,
            )

        url = (server_verify_url or "").strip()
        if not url:
            return result

        # Xác minh máy chủ từ xa nếu được cấu hình (có connect/read timeout, giới hạn retry, cho phép hủy)
        import httpx

        if on_waiting_server is not None:
            try:
                on_waiting_server("Đang chờ máy chủ xác thực...")
            except Exception:
                pass

        last_exc: Exception | None = None
        for attempt in range(max(1, int(max_retries) + 1)):
            if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
                result.update(ok=False, state="cancelled", can_proceed=False, error="Đã hủy xác minh.")
                return result
            try:
                t_net = time.perf_counter()
                with httpx.Client(timeout=httpx.Timeout(connect=connect_timeout, read=read_timeout, write=3.0, pool=3.0)) as cli:
                    resp = cli.get(url)
                net_ms = round((time.perf_counter() - t_net) * 1000.0, 1)
                result["network_latency_ms"] = net_ms
                if resp.status_code in (401, 403):
                    # KHÔNG retry lỗi xác thực / hết quyền
                    result.update(
                        ok=False,
                        state="auth_failed",
                        badge="Xác thực thất bại",
                        detail=f"Máy chủ từ chối xác thực (HTTP {resp.status_code}).",
                        can_proceed=False,
                        error=f"Xác thực tài khoản thất bại (HTTP {resp.status_code}).",
                    )
                    return result
                if resp.status_code == 200:
                    return result
                last_exc = RuntimeError(f"HTTP {resp.status_code}")
            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt >= max_retries:
                    result.update(
                        ok=False,
                        state="timeout",
                        badge="Quá thời gian chờ",
                        detail="Không thể kết nối máy chủ xác thực. Vui lòng kiểm tra kết nối mạng.",
                        can_proceed=False,
                        error="Không thể kết nối máy chủ xác thực. Vui lòng kiểm tra kết nối mạng.",
                    )
                    return result
            except Exception as exc:
                last_exc = exc
                if attempt >= max_retries:
                    result.update(
                        ok=False,
                        state="offline",
                        badge="Mất kết nối máy chủ",
                        detail="Không thể kết nối máy chủ xác thực. Vui lòng kiểm tra kết nối mạng.",
                        can_proceed=False,
                        error=f"Không thể kết nối máy chủ xác thực: {exc}",
                    )
                    return result
            time.sleep(0.35)

        if last_exc is not None:
            result.update(ok=False, state="error", can_proceed=False, error=str(last_exc))
        return result

    def _init_db(self) -> None:
        with self._conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS customers (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    full_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    password_salt TEXT NOT NULL,
                    is_locked INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS license_keys (
                    license_key TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL,
                    days INTEGER NOT NULL,
                    max_devices INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'unused',
                    assigned_customer_id TEXT DEFAULT '',
                    activated_at TEXT DEFAULT '',
                    expires_at TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS license_devices (
                    license_key TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    device_name TEXT NOT NULL,
                    bound_at TEXT NOT NULL,
                    PRIMARY KEY (license_key, device_id)
                );
                CREATE TABLE IF NOT EXISTS active_session (
                    slot INTEGER PRIMARY KEY CHECK (slot = 1),
                    customer_id TEXT NOT NULL,
                    remember INTEGER DEFAULT 1,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS activation_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    customer_id TEXT,
                    license_key TEXT,
                    action TEXT NOT NULL,
                    detail TEXT
                );
                """
            )

    def _log(self, conn: sqlite3.Connection, action: str, customer_id: str = "", license_key: str = "", detail: str = "") -> None:
        conn.execute(
            "INSERT INTO activation_logs(timestamp, customer_id, license_key, action, detail) VALUES (?,?,?,?,?)",
            (_iso(_utc_now()), customer_id, mask_license_key(license_key) if license_key else "", action, detail),
        )

    # ------------------------------------------------------------------
    # TÀI KHOẢN KHÁCH HÀNG: ĐĂNG KÝ · ĐĂNG NHẬP · ĐỔI MẬT KHẨU · ĐĂNG XUẤT
    # ------------------------------------------------------------------
    def register_customer(self, email: str, full_name: str, password: str) -> tuple[bool, str, str]:
        em = (email or "").strip().lower()
        fn = (full_name or "").strip()
        if not em or "@" not in em:
            return False, "Email không hợp lệ.", ""
        if len(password or "") < 6:
            return False, "Mật khẩu phải từ 6 ký tự trở lên.", ""
        cid = "CUS-" + secrets.token_hex(4).upper()
        salt = secrets.token_hex(16)
        phash = _hash_password(password, salt)
        try:
            with self._conn() as c:
                c.execute(
                    "INSERT INTO customers(id, email, full_name, password_hash, password_salt, created_at) VALUES (?,?,?,?,?,?)",
                    (cid, em, fn or em.split("@")[0], phash, salt, _iso(_utc_now())),
                )
                c.execute(
                    "INSERT OR REPLACE INTO active_session(slot, customer_id, remember, updated_at) VALUES (1, ?, 1, ?)",
                    (cid, _iso(_utc_now())),
                )
                self._log(c, "REGISTER", cid, detail=em)
            return True, f"Đăng ký thành công tài khoản {em}.", cid
        except sqlite3.IntegrityError:
            return False, "Email này đã được đăng ký.", ""

    def login_customer(self, email: str, password: str, remember: bool = True) -> tuple[bool, str]:
        em = (email or "").strip().lower()
        with self._conn() as c:
            row = c.execute("SELECT * FROM customers WHERE email = ?", (em,)).fetchone()
            if row is None:
                return False, "Không tìm thấy tài khoản với email này."
            if int(row["is_locked"]):
                return False, "Tài khoản đang bị tạm khóa. Vui lòng liên hệ hỗ trợ Demo98."
            if _hash_password(password, row["password_salt"]) != row["password_hash"]:
                return False, "Mật khẩu không chính xác."
            c.execute(
                "INSERT OR REPLACE INTO active_session(slot, customer_id, remember, updated_at) VALUES (1, ?, ?, ?)",
                (row["id"], 1 if remember else 0, _iso(_utc_now())),
            )
            self._log(c, "LOGIN", row["id"], detail=em)
        return True, f"Xin chào {row['full_name']}!"

    def change_password(self, customer_id: str, old_password: str, new_password: str) -> tuple[bool, str]:
        if len(new_password or "") < 6:
            return False, "Mật khẩu mới phải từ 6 ký tự trở lên."
        with self._conn() as c:
            row = c.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
            if row is None:
                return False, "Không tìm thấy tài khoản."
            if _hash_password(old_password, row["password_salt"]) != row["password_hash"]:
                return False, "Mật khẩu hiện tại không đúng."
            salt = secrets.token_hex(16)
            c.execute(
                "UPDATE customers SET password_hash = ?, password_salt = ? WHERE id = ?",
                (_hash_password(new_password, salt), salt, customer_id),
            )
            self._log(c, "CHANGE_PASSWORD", customer_id)
        return True, "Đổi mật khẩu thành công."

    def logout(self) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM active_session WHERE slot = 1")

    # ------------------------------------------------------------------
    # QUẢN TRỊ BẢN QUYỀN (TẠO KEY HÀNG LOẠT · GIA HẠN · THU HỒI · RESET THIẾT BỊ)
    # ------------------------------------------------------------------
    def generate_license_keys(self, plan_id: str, count: int = 1) -> list[str]:
        if plan_id not in LICENSE_PLANS:
            raise ValueError(f"Gói bản quyền không hợp lệ: {plan_id}")
        spec = LICENSE_PLANS[plan_id]
        created: list[str] = []
        now = _iso(_utc_now())
        with self._conn() as c:
            for _ in range(max(1, min(500, int(count)))):
                segs = [secrets.token_hex(2).upper() for _ in range(4)]
                key = f"D98-{segs[0]}-{segs[1]}-{segs[2]}-{segs[3]}"
                c.execute(
                    "INSERT INTO license_keys(license_key, plan_id, days, max_devices, status, created_at) VALUES (?,?,?,?,?,?)",
                    (key, plan_id, int(spec["days"]), int(spec["max_devices"]), "unused", now),
                )
                created.append(key)
        return created

    def activate_license(self, license_key: str, customer_id: str | None = None, server_now: datetime.datetime | None = None) -> tuple[bool, str]:
        key = (license_key or "").strip().upper()
        now = server_now or _utc_now()
        with self._conn() as c:
            cid = customer_id
            if not cid:
                srow = c.execute("SELECT customer_id FROM active_session WHERE slot = 1").fetchone()
                if srow is None:
                    return False, "Vui lòng đăng nhập tài khoản trước khi kích hoạt mã bản quyền."
                cid = str(srow["customer_id"])

            krow = c.execute("SELECT * FROM license_keys WHERE license_key = ?", (key,)).fetchone()
            if krow is None:
                return False, "Mã bản quyền không tồn tại hoặc nhập sai."
            if krow["status"] == "revoked":
                return False, "Mã bản quyền này đã bị thu hồi."
            if krow["assigned_customer_id"] and krow["assigned_customer_id"] != cid:
                return False, "Mã bản quyền này đã được kích hoạt cho tài khoản khác."

            # Kiểm tra giới hạn thiết bị
            devs = c.execute("SELECT device_id FROM license_devices WHERE license_key = ?", (key,)).fetchall()
            dev_ids = {str(d["device_id"]) for d in devs}
            if self.device_id not in dev_ids and len(dev_ids) >= int(krow["max_devices"]):
                return False, f"Đã đạt giới hạn {krow['max_devices']} thiết bị. Liên hệ quản trị để Reset thiết bị."

            if not krow["activated_at"]:
                exp = now + datetime.timedelta(days=int(krow["days"]))
                c.execute(
                    "UPDATE license_keys SET status='active', assigned_customer_id=?, activated_at=?, expires_at=? WHERE license_key=?",
                    (cid, _iso(now), _iso(exp), key),
                )
            if self.device_id not in dev_ids:
                c.execute(
                    "INSERT INTO license_devices(license_key, device_id, device_name, bound_at) VALUES (?,?,?,?)",
                    (key, self.device_id, platform.node() or "Windows PC", _iso(now)),
                )
            self._log(c, "ACTIVATE", cid, key, f"plan={krow['plan_id']}")
        return True, f"Kích hoạt thành công {LICENSE_PLANS.get(krow['plan_id'], {}).get('name', krow['plan_id'])}!"

    def renew_license(self, license_key: str, extra_days: int) -> tuple[bool, str]:
        key = (license_key or "").strip().upper()
        with self._conn() as c:
            row = c.execute("SELECT * FROM license_keys WHERE license_key = ?", (key,)).fetchone()
            if row is None:
                return False, "Không tìm thấy mã bản quyền."
            base = _parse_iso(row["expires_at"]) if row["expires_at"] else _utc_now()
            if base < _utc_now():
                base = _utc_now()
            new_exp = base + datetime.timedelta(days=int(extra_days))
            c.execute(
                "UPDATE license_keys SET status='active', days = days + ?, expires_at = ? WHERE license_key = ?",
                (int(extra_days), _iso(new_exp), key),
            )
            self._log(c, "RENEW", row["assigned_customer_id"] or "", key, f"+{extra_days}d")
        return True, f"Đã gia hạn thêm {extra_days} ngày cho {mask_license_key(key)}."

    def revoke_license(self, license_key: str) -> tuple[bool, str]:
        key = (license_key or "").strip().upper()
        with self._conn() as c:
            cur = c.execute("UPDATE license_keys SET status='revoked' WHERE license_key = ?", (key,))
            if cur.rowcount == 0:
                return False, "Không tìm thấy mã bản quyền."
            self._log(c, "REVOKE", "", key)
        return True, f"Đã thu hồi mã bản quyền {mask_license_key(key)}."

    def reset_license_devices(self, license_key: str) -> tuple[bool, str]:
        key = (license_key or "").strip().upper()
        with self._conn() as c:
            c.execute("DELETE FROM license_devices WHERE license_key = ?", (key,))
            self._log(c, "RESET_DEVICES", "", key)
        return True, f"Đã reset toàn bộ thiết bị liên kết cho {mask_license_key(key)}."

    def set_customer_locked(self, customer_id: str, locked: bool) -> None:
        with self._conn() as c:
            c.execute("UPDATE customers SET is_locked = ? WHERE id = ?", (1 if locked else 0, customer_id))
            self._log(c, "LOCK" if locked else "UNLOCK", customer_id)

    def get_current_status(self, server_now: datetime.datetime | None = None) -> LicenseStatusSnapshot:
        now = server_now or _utc_now()
        with self._conn() as c:
            srow = c.execute("SELECT customer_id FROM active_session WHERE slot = 1").fetchone()
            if srow is None:
                return LicenseStatusSnapshot(signed_in=False)
            crow = c.execute("SELECT * FROM customers WHERE id = ?", (srow["customer_id"],)).fetchone()
            if crow is None:
                return LicenseStatusSnapshot(signed_in=False)

            krow = c.execute(
                "SELECT * FROM license_keys WHERE assigned_customer_id = ? AND status = 'active' ORDER BY expires_at DESC LIMIT 1",
                (crow["id"],),
            ).fetchone()
            snap = LicenseStatusSnapshot(
                signed_in=True,
                customer_id=str(crow["id"]),
                full_name=str(crow["full_name"]),
                email=str(crow["email"]),
                is_locked=bool(crow["is_locked"]),
            )
            if krow is None:
                return snap

            plan_id = str(krow["plan_id"])
            plan_meta = LICENSE_PLANS.get(plan_id, {"name": plan_id, "days": int(krow["days"]), "max_devices": int(krow["max_devices"])})
            exp_dt = _parse_iso(krow["expires_at"])
            act_dt = _parse_iso(krow["activated_at"])
            rem_sec = int((exp_dt - now).total_seconds())
            tot_sec = max(1, int((exp_dt - act_dt).total_seconds()))
            devs = c.execute("SELECT COUNT(*) AS cnt FROM license_devices WHERE license_key = ?", (krow["license_key"],)).fetchone()

            is_life = plan_id == "lifetime"
            is_exp = (not is_life) and (rem_sec <= 0)
            rem_lvl = ""
            if is_exp:
                rem_lvl = "expired"
            elif not is_life:
                if rem_sec <= 3600:
                    rem_lvl = "1h"
                elif rem_sec <= 86400:
                    rem_lvl = "24h"
                elif rem_sec <= 3 * 86400:
                    rem_lvl = "3d"
                elif rem_sec <= 7 * 86400:
                    rem_lvl = "7d"

            snap.plan_id = plan_id
            snap.plan_name = str(plan_meta["name"])
            snap.verified = (not is_exp) and (not snap.is_locked)
            snap.masked_key = mask_license_key(str(krow["license_key"]))
            snap.activated_at = str(krow["activated_at"])
            snap.expires_at = str(krow["expires_at"])
            snap.is_lifetime = is_life
            snap.is_expired = is_exp
            snap.remaining_seconds = max(0, rem_sec)
            snap.total_seconds = tot_sec
            snap.devices_used = int(devs["cnt"]) if devs else 0
            snap.max_devices = int(krow["max_devices"])
            snap.reminder_level = rem_lvl
            return snap

    def list_all_keys(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                """
                SELECT
                    lk.*,
                    COALESCE(cu.full_name, '') AS customer_name,
                    COALESCE(cu.email, '') AS customer_email,
                    (SELECT COUNT(*) FROM license_devices ld WHERE ld.license_key = lk.license_key) AS devices_used
                FROM license_keys lk
                LEFT JOIN customers cu ON cu.id = lk.assigned_customer_id
                ORDER BY lk.created_at DESC
                LIMIT 500
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def list_activation_logs(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM activation_logs ORDER BY id DESC LIMIT 100").fetchall()
            return [dict(r) for r in rows]
