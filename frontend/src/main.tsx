import { StrictMode, useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation } from "react-router-dom";
import { AccountPage, Explore, LinksPage, NewAccount, OddLinesPage, Overview, Recharge } from "./Admin";
import { api, FundsContext, KindContext, session, useAction, type Service, type User } from "./api";
import { Numbers } from "./Numbers";
import { Dashboard, Leads, Wallet } from "./Client";
import { Contacts } from "./Contacts";
import { Forgot, Reset } from "./Passwords";
import { Talk } from "./Talk";
import { Empty, Loading, Notice, Pulse } from "./ui";
import "./styles.css";

type SignIn = (user: User, token: string) => void;

function Login({ admin, signIn }: { admin: boolean; signIn: SignIn }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const { token, user } = await api<{ token: string; user: User }>("/login", "POST", { email, password, admin });
      signIn(user, token);
    });
  };
  return (
    <main className="login">
      <Pulse />
      <form onSubmit={submit}>
        <p className="brand">Caller Agent</p>
        <h1>{admin ? "Admin login" : "Log in"}</h1>
        <label>Email<input type="email" autoComplete="username" required maxLength={200} value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label>Password<input type="password" autoComplete="current-password" required maxLength={200} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <Notice bad>{error}</Notice>
        <button className="primary" disabled={busy}>{busy ? "Logging in…" : "Log in"}</button>
        <p className="dim links"><Link to={`/forgot?email=${encodeURIComponent(email)}${admin ? "&admin=1" : ""}`}>Forgot your password?</Link>{admin ? <Link to="/login">Not an admin? Log in here</Link> : <Link to="/admin">Admin login</Link>}</p>
      </form>
    </main>
  );
}

function Password({ user, signIn }: { user: User; signIn: SignIn }) {
  const [form, setForm] = useState({ current: "", new: "", again: "" });
  const [said, setSaid] = useState("");
  const { busy, error, setError, run } = useAction();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSaid("");
    if (form.new !== form.again) return setError("The two new passwords don't match.");
    void run(async () => {
      const reply = await api<{ token: string; user: User }>("/password", "POST", { current: form.current, new: form.new });
      setForm({ current: "", new: "", again: "" });
      setSaid("Password changed. Other devices are logged out.");
      signIn(reply.user, reply.token);
    });
  };
  const field = (key: keyof typeof form, label: string, auto: string) => (
    <label>{label}<input type="password" required autoComplete={auto} maxLength={200} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} /></label>
  );
  return (
    <div className="narrow">
      <h1>{user.must_change_password ? "Choose your password" : "Change password"}</h1>
      <form onSubmit={submit}>
        {field("current", user.must_change_password ? "Temporary password" : "Current password", "current-password")}
        {field("new", "New password, 10 characters or more", "new-password")}
        {field("again", "New password again", "new-password")}
        <Notice bad>{error}</Notice><Notice>{said}</Notice>
        <button className="primary" disabled={busy}>{busy ? "Saving…" : "Save password"}</button>
      </form>
    </div>
  );
}

const TOP_UP: Record<string, string> = { plivo: "https://cx.plivo.com/" };

/** Warns the admin on every page when Plivo is out of money. */
function AdminFunds({ children }: { children: ReactNode }) {
  const [services, setServices] = useState<Service[]>([]);
  const [checking, setChecking] = useState(true);
  const ask = useCallback(async (method: "GET" | "POST") => {
    setChecking(true);
    try {
      const found = await api<Service[]>("/admin/funds", method);
      setServices(found);
      return found;
    } finally { setChecking(false); }
  }, []);
  useEffect(() => {
    const look = () => void ask("GET").catch(() => {}); // the page itself says when the server can't be reached
    look();
    const timer = setInterval(look, 5 * 60_000);
    return () => clearInterval(timer);
  }, [ask]);
  const check = useCallback(() => ask("POST"), [ask]);
  return (
    <FundsContext value={{ services, checking, check }}>
      {services.filter((s) => s.message).map((s) => (
        <Notice bad key={s.key}>{s.message} {s.state !== "key" && <a href={TOP_UP[s.key]} target="_blank" rel="noopener noreferrer">Open {s.name}</a>}</Notice>
      ))}
      {children}
    </FundsContext>
  );
}

function Shell({ user, signOut }: { user: User; signOut: () => void }) {
  const { pathname } = useLocation();
  const page = pathname.split("/")[1]; // opening a lead keeps the list where it was
  useEffect(() => { window.scrollTo(0, 0); }, [page]);
  const links = user.must_change_password ? [] : user.admin
    ? [["/", "Accounts"], ["/explore", "Explore"], ["/recharge", "Recharge"], ["/links", "Numbers"], ["/odd-lines", "Speech"], ["/talk", "Talk"]]
    : [["/", "Home"], ["/leads", "Leads"], ["/contacts", "Contacts"], ["/talk", "Talk"], ["/numbers", "Numbers"], ["/wallet", "Wallet"]];
  return (
    <>
      <header className="bar">
        <Link to="/" className="brand">Caller Agent</Link>
        <nav aria-label="Main">{links.map(([to, name]) => <NavLink key={to} to={to} end={to === "/"}>{name}</NavLink>)}</nav>
        <div className="who"><Link to="/password" title="Change password">{user.admin ? "Admin" : user.account}</Link><button className="quiet" onClick={signOut}>Log out</button></div>
      </header>
      <main className="page"><KindContext value={user.kind}>{user.admin && !user.must_change_password ? <AdminFunds><Outlet /></AdminFunds> : <Outlet />}</KindContext></main>
    </>
  );
}

function App() {
  const [user, setUser] = useState<User | null | undefined>(session.get() ? undefined : null);
  const [error, setError] = useState("");
  const { pathname } = useLocation();
  const signIn: SignIn = (next, token) => { session.set(token); setUser(next); };
  const check = () => {
    setError("");
    api<User>("/me").then(setUser, (e) => (session.get() ? setError(e.message) : setUser(null)));
  };
  useEffect(() => {
    if (session.get()) check();
    const out = () => setUser(null);
    window.addEventListener("signed-out", out);
    return () => window.removeEventListener("signed-out", out);
  }, []);
  const signOut = () => {
    void api("/logout", "POST").catch(() => {});
    session.clear();
    setUser(null);
  };
  if (pathname === "/reset") return <Routes><Route path="/reset" element={<Reset onDone={() => { session.clear(); setUser(null); }} />} /></Routes>;
  if (user === undefined) return <Loading error={error} retry={check} />;
  if (!user) return (
    <Routes>
      <Route path="/admin" element={<Login key="admin" admin signIn={signIn} />} />
      <Route path="/forgot" element={<Forgot />} />
      <Route path="*" element={<Login key="school" admin={false} signIn={signIn} />} />
    </Routes>
  );
  const lost = <Empty title="We couldn't find that page"><Link className="button" to="/">Go home</Link></Empty>;
  return (
    <Routes>
      <Route element={<Shell user={user} signOut={signOut} />}>
        <Route path="/password" element={<Password user={user} signIn={signIn} />} />
        <Route path="/login" element={<Navigate to="/" replace />} />
        <Route path="/admin" element={<Navigate to="/" replace />} />
        {user.must_change_password ? <Route path="*" element={<Navigate to="/password" replace />} /> : user.admin ? <>
          <Route path="/" element={<Overview />} />
          <Route path="/explore" element={<Explore />} />
          <Route path="/recharge" element={<Recharge />} />
          <Route path="/links" element={<LinksPage />} />
          <Route path="/odd-lines" element={<OddLinesPage />} />
          <Route path="/talk" element={<Talk admin />} />
          <Route path="/accounts/new" element={<NewAccount />} />
          <Route path="/accounts/:id" element={<AccountPage />} />
          <Route path="/accounts/:account/leads" element={<Leads admin />} />
          <Route path="/accounts/:account/leads/:id" element={<Leads admin />} />
          <Route path="*" element={lost} />
        </> : <>
          <Route path="/" element={<Dashboard />} />
          <Route path="/leads" element={<Leads />} />
          <Route path="/leads/:id" element={<Leads />} />
          <Route path="/contacts" element={<Contacts />} />
          <Route path="/talk" element={<Talk />} />
          <Route path="/numbers" element={<Numbers />} />
          <Route path="/wallet" element={<Wallet />} />
          <Route path="*" element={lost} />
        </>}
      </Route>
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><HashRouter><App /></HashRouter></StrictMode>);
