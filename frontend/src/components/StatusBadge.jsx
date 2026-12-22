import { CheckCircle2, AlertTriangle, HelpCircle } from "lucide-react";

export default function StatusBadge({ status, label, prominent = false }) {
  if (status === "consistent") {
    return (
      <span
        className={`inline-flex items-center gap-2 rounded-md font-semibold bg-[#ECFDF5] text-[#047857] border border-[#A7F3D0] ${
          prominent ? "px-4 py-2 text-base sm:text-lg" : "px-2.5 py-1 text-xs"
        }`}
      >
        <CheckCircle2 className={prominent ? "w-5 h-5 shrink-0" : "w-3.5 h-3.5 shrink-0"} aria-hidden="true" />
        <span>{label || "Correct – No Mismatches Detected"}</span>
      </span>
    );
  }

  if (status === "suspicious") {
    return (
      <span
        className={`inline-flex items-center gap-2 rounded-md font-semibold bg-[#FEF2F2] text-[#B91C1C] border border-[#FECACA] ${
          prominent ? "px-3.5 py-1.5 text-sm sm:text-base" : "px-2.5 py-1 text-xs"
        }`}
      >
        <AlertTriangle className={prominent ? "w-4 h-4 shrink-0" : "w-3.5 h-3.5 shrink-0"} aria-hidden="true" />
        <span>{label || "Suspicious: Manual Review Required"}</span>
      </span>
    );
  }

  return (
    <span
      className={`inline-flex items-center gap-2 rounded-md font-semibold bg-[#F1F5F9] text-[#334155] border border-[#CBD5E1] ${
        prominent ? "px-3.5 py-1.5 text-sm sm:text-base" : "px-2.5 py-1 text-xs"
      }`}
    >
      <HelpCircle className={prominent ? "w-4 h-4 shrink-0" : "w-3.5 h-3.5 shrink-0"} aria-hidden="true" />
      <span>{label || "Manual Review Required"}</span>
    </span>
  );
}
