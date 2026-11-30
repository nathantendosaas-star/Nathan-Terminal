export function authHeaders(): Record<string, string> {
  if (typeof window === "undefined") return {};
  const token = window.sessionStorage.getItem("nt_access_token") || "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}
