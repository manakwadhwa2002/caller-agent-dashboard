import { Notice } from "./ui";

/** A preview only: buying numbers isn't built yet. */
export function Numbers() {
  return (
    <>
      <div className="title"><h1>Your own phone number</h1><span className="tag">Coming soon</span></div>
      <Notice>Buying a number isn't available yet. Until it is, calls go out from our shared number.</Notice>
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
