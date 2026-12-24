-- Demo98 VietSub Pro — Commercial Licensing & Customer Account Schema (Supabase / PostgreSQL)
-- Phân biệt hoàn toàn Software License Key với Gemini API Key.

CREATE TABLE IF NOT EXISTS public.customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL,
    is_locked BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.license_plans (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    duration_days INTEGER NOT NULL,
    max_devices INTEGER NOT NULL DEFAULT 1,
    is_lifetime BOOLEAN NOT NULL DEFAULT FALSE
);

INSERT INTO public.license_plans (id, name, duration_days, max_devices, is_lifetime) VALUES
    ('trial_3d',  'Dùng thử 3 ngày',       3,     1, FALSE),
    ('plan_7d',   'Gói 7 ngày',            7,     1, FALSE),
    ('plan_30d',  'Gói 30 ngày (Pro)',     30,    2, FALSE),
    ('plan_90d',  'Gói 90 ngày (Pro)',     90,    2, FALSE),
    ('plan_180d', 'Gói 180 ngày (Studio)', 180,   3, FALSE),
    ('plan_365d', 'Gói 365 ngày (Studio)', 365,   3, FALSE),
    ('lifetime',  'Vĩnh viễn (Lifetime)',  36500, 5, TRUE)
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.license_keys (
    license_key TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES public.license_plans(id),
    customer_id UUID REFERENCES public.customers(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'unused' CHECK (status IN ('unused', 'active', 'expired', 'revoked')),
    max_devices INTEGER NOT NULL DEFAULT 1,
    activated_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.license_devices (
    license_key TEXT NOT NULL REFERENCES public.license_keys(license_key) ON DELETE CASCADE,
    device_fingerprint TEXT NOT NULL,
    device_name TEXT NOT NULL DEFAULT '',
    bound_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (license_key, device_fingerprint)
);

CREATE TABLE IF NOT EXISTS public.activation_logs (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    customer_id UUID REFERENCES public.customers(id) ON DELETE SET NULL,
    license_key_masked TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);

-- Bật Row Level Security (RLS) để bảo vệ dữ liệu khách hàng trên Supabase
ALTER TABLE public.customers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.license_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.license_devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.activation_logs ENABLE ROW LEVEL SECURITY;
