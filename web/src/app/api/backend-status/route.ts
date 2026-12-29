import { NextResponse } from "next/server";
import type { HealthResponse } from "@/lib/api-types";

const BACKEND_BASE =
  process.env.NEXT_PUBLIC_AUDITPROOF_API_URL?.replace(/\/+$/, "") ||
  "http://127.0.0.1:8000/api/v1";

export async function GET() {
  try {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 600);
    const res = await fetch(`${BACKEND_BASE}/health`, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
      cache: "no-store",
    });
    clearTimeout(timeout);

    if (!res.ok) {
      return NextResponse.json({ reachable: false }, { status: 200 });
    }
    const health = (await res.json()) as HealthResponse;
    return NextResponse.json({ reachable: true, health }, { status: 200 });
  } catch {
    return NextResponse.json({ reachable: false }, { status: 200 });
  }
}
