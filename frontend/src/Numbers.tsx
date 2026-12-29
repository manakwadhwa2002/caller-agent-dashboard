import { useLoad, type PhoneNumber } from "./api";
import { Notice } from "./ui";

/** The linked number, and a preview: buying numbers isn't built yet. */
export function Numbers() {
  const { data } = useLoad<PhoneNumber[]>("/numbers");
  return (
    <>
      <div className="title"><h1>Your phone numbers</h1></div>
      {data && (data.length ? (
        <table><thead><tr><th>Phone number</th><th>Agent</th><th>What it does</th></tr></thead>
          <tbody>{data.map((n) => <tr key={n.id}><td data-label="Phone number" className="strong">{n.phone}</td><td data-label="Agent">{n.label}</td><td data-label="What it does">{n.about}</td></tr>)}</tbody></table>
      ) : <Notice>No number is linked to your account. Your account manager can link one.</Notice>)}
      <div className="title"><h2>Buy a number</h2><span className="tag">Coming soon</span></div>
      <Notice>Buying a number yourself isn't available yet.</Notice>
      <form className="search" onSubmit={(e) => e.preventDefault()}>
        <input disabled aria-label="Search for a number (coming soon)" placeholder="Starting digits, like 80" />
        <button disabled>Search</button>
      </form>
      <ul className="soon">
        <li><b>Pick a number</b>Search Indian numbers and choose the one you like.</li>
        <li><b>Pay from your wallet</b>Use the credits you already have.</li>
        <li><b>People know it's you</b>They always see the same number and can call it back.</li>
      </ul>
    </>
  );
}
