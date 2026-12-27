// Meta's download server doesn't let browsers fetch the splitter's weights directly, so the site passes them
// through, unchanged and only when a player asks (split-worker.js). The weights are never stored on the site.
export async function onRequest({ params }) {
  const path = [].concat(params.path || []).join("/");
  if (path.includes("..") || !path.endsWith(".th")) return new Response("Not found", { status: 404 });
  const upstream = await fetch("https://dl.fbaipublicfiles.com/demucs/" + path);
  if (!upstream.ok) return new Response("Meta's server said " + upstream.status, { status: 502 });
  const headers = new Headers({ "Content-Type": "application/zip" });
  const length = upstream.headers.get("Content-Length");
  if (length) headers.set("Content-Length", length);
  return new Response(upstream.body, { status: 200, headers });
}
