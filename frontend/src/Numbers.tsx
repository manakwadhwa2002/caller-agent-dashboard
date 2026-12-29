import { useLoad } from "./api";
import { Notice } from "./ui";

/** The linked number, and a preview: buying numbers isn't built yet. */
export function Numbers() {
  const { data } = useLoad<{ phone: string }>("/number");
  return (
    <>
      <div className="title"><h1>Your phone number</h1></div>
      {data && <div className="card mint balance"><span>{data.phone ? "Calls to and from this number are handled by your agent" : "No number is linked to your account. Your account manager can link one."}</span>{data.phone && <b>{data.phone}</b>}</div>}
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
