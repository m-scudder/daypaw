// Serves the static page from public/ and saves early access emails in D1.
const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });

const EMAIL = /^[^\s@<>"',;()]+@[^\s@<>"',;()]+\.[^\s@<>"',;()]{2,}$/;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== "/api/signup") return env.ASSETS.fetch(request);
    if (request.method !== "POST") return json({ error: "Use POST" }, 405);

    // Only this site's own page may submit.
    if (request.headers.get("Origin") !== url.origin) return json({ error: "Not allowed" }, 403);

    const ip = request.headers.get("CF-Connecting-IP") || "local";
    const { success } = await env.SIGNUP_LIMIT.limit({ key: ip });
    if (!success) return json({ error: "Too many requests" }, 429);

    const text = await request.text();
    if (text.length > 1000) return json({ error: "Too large" }, 413);
    let email;
    try {
      email = JSON.parse(text).email;
    } catch {
      return json({ error: "Invalid request" }, 400);
    }
    email = typeof email === "string" ? email.trim().toLowerCase() : "";
    if (email.length > 254 || !EMAIL.test(email)) return json({ error: "Invalid email" }, 400);

    try {
      // Same answer for new and repeat signups, so nobody can check who is on the list.
      await env.DB.prepare("INSERT INTO signups (email) VALUES (?) ON CONFLICT (email) DO NOTHING").bind(email).run();
      return json({ ok: true });
    } catch (error) {
      console.error("Signup failed", error?.message);
      return json({ error: "Could not save" }, 500);
    }
  },
};
