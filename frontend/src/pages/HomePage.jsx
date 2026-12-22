import { Link } from "react-router-dom";
import { ArrowRight, ShieldAlert, FileText, CheckSquare, UploadCloud, ClipboardCheck } from "lucide-react";
import { useAuth } from "../context/AuthContext";

const SUPPORTED_DOCUMENTS = [
  {
    title: "SSLC / 10th Marks Card – Karnataka State Board",
    description:
      "Preliminary screening of Karnataka SSLC marks statements against the Karnataka State Board reference category.",
  },
  {
    title: "10th Marks Card – CBSE Board",
    description:
      "Dedicated screening of CBSE Class 10 marks cards strictly against CBSE-specific reference templates.",
  },
  {
    title: "PUC Marks Card",
    description:
      "Checks Pre-University Certificate statements for student identifiers, examination details, and layout consistency.",
  },
  {
    title: "Degree Semester Marks Card",
    description:
      "Reviews university semester grade cards for missing details, alignment irregularities, and reference alignment.",
  },
  {
    title: "Course Completion Certificate",
    description:
      "Inspects institutional completion certificates for text consistency, seals, and structural differences.",
  },
  {
    title: "College Identity Card",
    description:
      "Screens student identity cards for photograph placement, institution text, QR/barcode payloads, and card geometry.",
  },
];

const WORKFLOW_OVERVIEW = [
  {
    step: "Step 1",
    title: "Select Document Type & Board",
    icon: CheckSquare,
    description:
      "Choose the academic document category and, for 10th Marks Cards, select CBSE or Karnataka State Board so the correct reference is used.",
  },
  {
    step: "Step 2",
    title: "Upload Document",
    icon: UploadCloud,
    description:
      "Submit a PDF, JPG, JPEG, or PNG file (up to 10 MB) and preview it before running preliminary screening.",
  },
  {
    step: "Step 3",
    title: "Review Screening Report",
    icon: ClipboardCheck,
    description:
      "Inspect extracted fields, reference comparison outcomes, and highlighted regions requiring manual review.",
  },
];

export default function HomePage() {
  const { user } = useAuth();

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 py-10 space-y-12">
      {/* Hero Section */}
      <section className="card-surface p-6 sm:p-10 bg-white">
        <div className="max-w-3xl space-y-5">
          <div className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[#1D4ED8] bg-[#EFF6FF] border border-[#BFDBFE] px-2.5 py-1 rounded-md">
            <FileText className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Academic Document Preliminary Screening</span>
          </div>

          <h1 className="text-3xl sm:text-4xl font-bold text-[#0F2744] leading-tight">
            Screen Academic Marks Cards, Certificates, and Identity Cards Against Reference Formats
          </h1>

          <p className="text-base text-[#334155] leading-relaxed">
            ProofCheck helps reviewers identify missing fields, text inconsistencies, and suspicious
            visual modifications in academic documents by comparing uploads against organized
            reference samples.
          </p>

          <div className="flex flex-wrap items-center gap-3 pt-1">
            <Link to={user ? "/dashboard" : "/login"} className="btn-primary">
              <span>Start Document Verification</span>
              <ArrowRight className="w-4 h-4" aria-hidden="true" />
            </Link>
            <Link to={user ? "/references" : "/register"} className="btn-secondary">
              <span>{user ? "View Reference Library" : "Create Account"}</span>
            </Link>
          </div>

          <div className="mt-4 p-4 rounded-md bg-[#FFFBEB] border border-[#FDE68A] flex items-start gap-3">
            <ShieldAlert className="w-5 h-5 text-[#B45309] shrink-0 mt-0.5" aria-hidden="true" />
            <p className="text-xs sm:text-sm text-[#78350F] leading-relaxed">
              <strong>Preliminary Screening Notice:</strong> ProofCheck does not claim 100% forgery
              or authenticity detection and is not connected to government, examination board, or
              university databases. All results require official manual verification.
            </p>
          </div>
        </div>
      </section>

      {/* Simple User Verification Steps */}
      <section className="space-y-4">
        <div>
          <h2 className="text-xl font-semibold text-[#0F2744]">Verification Process</h2>
          <p className="text-sm text-[#475569] mt-1">
            Screen an academic document in three straightforward steps.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {WORKFLOW_OVERVIEW.map((item) => {
            const Icon = item.icon;
            return (
              <div key={item.step} className="card-surface p-6 flex flex-col gap-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wide text-[#1D4ED8]">
                    {item.step}
                  </span>
                  <Icon className="w-5 h-5 text-[#0F2744]" aria-hidden="true" />
                </div>
                <h3 className="text-base font-semibold text-[#0F2744]">{item.title}</h3>
                <p className="text-sm text-[#475569] leading-relaxed">{item.description}</p>
              </div>
            );
          })}
        </div>
      </section>

      {/* Supported Document Categories */}
      <section className="space-y-4">
        <div>
          <h2 className="text-xl font-semibold text-[#0F2744]">Supported Document Categories</h2>
          <p className="text-sm text-[#475569] mt-1">
            Every upload is matched strictly within its selected category and issuing board.
          </p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {SUPPORTED_DOCUMENTS.map((doc, idx) => (
            <div key={doc.title} className="card-surface p-5 space-y-2">
              <span className="text-xs font-mono-code text-[#64748B]">0{idx + 1}</span>
              <h3 className="text-base font-semibold text-[#0F2744]">{doc.title}</h3>
              <p className="text-sm text-[#475569] leading-relaxed">{doc.description}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
