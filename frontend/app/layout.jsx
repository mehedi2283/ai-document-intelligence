import { Archivo } from "next/font/google";
import Link from "next/link";
import Nav from "../components/Nav";
import "./globals.css";

const archivo = Archivo({ subsets: ["latin"], axes: ["wdth"], variable: "--font-archivo", display: "swap" });

export const metadata = {
  title: "Invoice desk",
  description: "Upload invoices, review what the system extracted, and fix anything that doesn't add up.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en" className={archivo.variable}>
      <body>
        <a className="skip" href="#main">Skip to content</a>
        <header className="topbar">
          <Link href="/" className="brand">Invoice desk</Link>
          <Nav />
        </header>
        <main id="main">{children}</main>
      </body>
    </html>
  );
}
