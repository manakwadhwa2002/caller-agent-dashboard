import { StrictMode, useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation } from "react-router-dom";
import { AccountPage, NewAccount, Overview, Plans } from "./Admin";
import { api, KindContext, session, useAction, type User } from "./api";
import { Numbers } from "./Numbers";
import { Dashboard, Leads, Wallet } from "./Client";
import { Contacts } from "./Contacts";
import { Empty, Loading, Notice } from "./ui";
import "./styles.css";

type SignIn = (user: User, token: string) => void;
const BARS = [14, 30, 52, 26, 70, 96, 44, 82, 60, 100, 38, 74, 50, 88, 34, 62, 24, 46, 18, 32];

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
      <svg viewBox="0 0 400 200" preserveAspectRatio="none" aria-hidden="true" className="pulse">
        {BARS.map((h, i) => <rect key={i} className={`b${i % 5} ${h === 100 ? "hot" : ""}`} x={i * 20 + 7} y={100 - h * 0.9} width="6" height={h * 1.8} />)}
      </svg>
      <form onSubmit={submit}>
        <p className="brand">Caller Agent</p>
        <h1>{admin ? "Admin login" : "Log in"}</h1>
        <label>Email<input type="email" autoComplete="username" required maxLength={200} value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label>Password<input type="password" autoComplete="current-password" required maxLength={200} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <Notice bad>{error}</Notice>
        <button className="primary" disabled={busy}>{busy ? "Logging in…" : "Log in"}</button>
        <p className="dim">{admin ? <Link to="/login">Not an admin? Log in here</Link> : "Forgot your password? Ask your account manager for a new one."}</p>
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

function Shell({ user, signOut }: { user: User; signOut: () => void }) {
  const { pathname } = useLocation();
  const page = pathname.split("/")[1]; // opening a lead keeps the list where it was
  useEffect(() => { window.scrollTo(0, 0); }, [page]);
  const links = user.must_change_password ? [] : user.admin
    ? [["/", "Accounts"], ["/plans", "Plans"]]
    : [["/", "Home"], ["/leads", "Leads"], ["/contacts", "Contacts"], ["/numbers", "Numbers"], ["/wallet", "Wallet"]];
  return (
    <>
      <header className="bar">
        <Link to="/" className="brand">Caller Agent</Link>
        <nav aria-label="Main">{links.map(([to, name]) => <NavLink key={to} to={to} end={to === "/"}>{name}</NavLink>)}</nav>
        <div className="who"><Link to="/password" title="Change password">{user.admin ? "Admin" : user.account}</Link><button className="quiet" onClick={signOut}>Log out</button></div>
      </header>
      <main className="page"><KindContext value={user.kind}><Outlet /></KindContext></main>
    </>
  );
}

function App() {
  const [user, setUser] = useState<User | null | undefined>(session.get() ? undefined : null);
  const [error, setError] = useState("");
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
  if (user === undefined) return <Loading error={error} retry={check} />;
  if (!user) return (
    <Routes>
      <Route path="/admin" element={<Login key="admin" admin signIn={signIn} />} />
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
          <Route path="/accounts/new" element={<NewAccount />} />
          <Route path="/accounts/:id" element={<AccountPage />} />
          <Route path="/plans" element={<Plans />} />
          <Route path="*" element={lost} />
        </> : <>
          <Route path="/" element={<Dashboard />} />
          <Route path="/leads" element={<Leads />} />
          <Route path="/leads/:id" element={<Leads />} />
          <Route path="/contacts" element={<Contacts />} />
          <Route path="/numbers" element={<Numbers />} />
          <Route path="/wallet" element={<Wallet />} />
          <Route path="*" element={lost} />
        </>}
      </Route>
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><HashRouter><App /></HashRouter></StrictMode>);
