import { useState } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { FileCheck2, Menu, X, LogOut } from "lucide-react";
import { useAuth } from "../context/AuthContext";

export default function Layout({ children }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [mobileOpen, setMobileOpen] = useState(false);

  const handleLogout = async () => {
    await logout();
    setMobileOpen(false);
    navigate("/login");
  };

  const navClass = ({ isActive }) =>
    `text-sm font-medium px-3 py-2 rounded-md transition-colors ${
      isActive
        ? "bg-[#EFF6FF] text-[#0F2744] border border-[#BFDBFE]"
        : "text-[#334155] hover:text-[#0F2744] hover:bg-[#F1F5F9]"
    }`;

  return (
    <div className="min-h-screen flex flex-col bg-[#F7F9FC] text-[#1E293B]">
      <header className="bg-white border-b border-[#E2E8F0] sticky top-0 z-30">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
          <Link
            to="/"
            className="flex items-center gap-2.5 text-[#0F2744] font-semibold text-lg tracking-tight"
          >
            <span className="w-8 h-8 rounded-md bg-[#0F2744] text-white flex items-center justify-center">
              <FileCheck2 className="w-4 h-4" aria-hidden="true" />
            </span>
            <span>ProofCheck</span>
          </Link>

          <nav className="hidden md:flex items-center gap-1.5" aria-label="Primary Navigation">
            <NavLink to="/" end className={navClass}>
              Home
            </NavLink>
            {user && (
              <>
                <NavLink to="/dashboard" className={navClass}>
                  Verification Dashboard
                </NavLink>
                <NavLink to="/references" className={navClass}>
                  Reference Documents
                </NavLink>
              </>
            )}
            <NavLink to="/privacy-terms" className={navClass}>
              Privacy &amp; Terms
            </NavLink>
          </nav>

          <div className="hidden md:flex items-center gap-2.5">
            {user ? (
              <>
                <span className="text-xs font-medium text-[#475569] border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1.5 rounded-md">
                  {user.full_name}
                </span>
                <button type="button" onClick={handleLogout} className="btn-secondary text-sm py-1.5 px-3">
                  <LogOut className="w-4 h-4" aria-hidden="true" />
                  <span>Sign Out</span>
                </button>
              </>
            ) : (
              <>
                <Link to="/login" className="btn-secondary text-sm py-1.5 px-3.5">
                  Sign In
                </Link>
                <Link to="/register" className="btn-primary text-sm py-1.5 px-3.5">
                  Create Account
                </Link>
              </>
            )}
          </div>

          <button
            type="button"
            className="md:hidden p-2 rounded-md border border-[#E2E8F0] text-[#334155] hover:bg-[#F1F5F9]"
            aria-label={mobileOpen ? "Close menu" : "Open menu"}
            onClick={() => setMobileOpen((prev) => !prev)}
          >
            {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
          </button>
        </div>

        {mobileOpen && (
          <div className="md:hidden border-t border-[#E2E8F0] bg-white px-4 py-3 space-y-1.5">
            <NavLink to="/" end className="block px-3 py-2 rounded-md text-sm font-medium text-[#1E293B] hover:bg-[#F1F5F9]" onClick={() => setMobileOpen(false)}>
              Home
            </NavLink>
            {user && (
              <>
                <NavLink to="/dashboard" className="block px-3 py-2 rounded-md text-sm font-medium text-[#1E293B] hover:bg-[#F1F5F9]" onClick={() => setMobileOpen(false)}>
                  Verification Dashboard
                </NavLink>
                <NavLink to="/references" className="block px-3 py-2 rounded-md text-sm font-medium text-[#1E293B] hover:bg-[#F1F5F9]" onClick={() => setMobileOpen(false)}>
                  Reference Documents
                </NavLink>
              </>
            )}
            <NavLink to="/privacy-terms" className="block px-3 py-2 rounded-md text-sm font-medium text-[#1E293B] hover:bg-[#F1F5F9]" onClick={() => setMobileOpen(false)}>
              Privacy &amp; Terms
            </NavLink>
            <div className="pt-2 border-t border-[#E2E8F0] flex flex-col gap-2">
              {user ? (
                <button type="button" onClick={handleLogout} className="btn-secondary w-full text-sm">
                  <LogOut className="w-4 h-4" />
                  <span>Sign Out ({user.full_name})</span>
                </button>
              ) : (
                <>
                  <Link to="/login" onClick={() => setMobileOpen(false)} className="btn-secondary w-full text-sm">
                    Sign In
                  </Link>
                  <Link to="/register" onClick={() => setMobileOpen(false)} className="btn-primary w-full text-sm">
                    Create Account
                  </Link>
                </>
              )}
            </div>
          </div>
        )}
      </header>

      <main className="flex-1">{children}</main>

      <footer className="bg-white border-t border-[#E2E8F0] mt-12">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-6 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4 text-xs text-[#64748B]">
          <div>
            <p className="font-semibold text-[#1E293B]">ProofCheck — Academic Document Screening System</p>
            <p className="mt-1">
              Preliminary screening tool only. Not an official government, board, or university verification authority.
            </p>
          </div>
          <div className="flex items-center gap-4">
            <Link to="/privacy-terms" className="hover:text-[#0F2744] underline-offset-2 hover:underline">
              Privacy &amp; Terms
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
