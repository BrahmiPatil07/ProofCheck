export default function PrivacyTermsPage() {
  return (
    <div className="max-w-4xl mx-auto px-4 sm:px-6 py-10">
      <article className="card-surface p-6 sm:p-10 space-y-8 text-sm text-[#334155] leading-relaxed">
        <header className="border-b border-[#E2E8F0] pb-4 space-y-1.5">
          <h1 className="text-2xl font-bold text-[#0F2744]">Privacy &amp; Terms</h1>
          <p className="text-xs sm:text-sm text-[#64748B]">
            How ProofCheck handles uploaded academic documents, account data, and automated
            preliminary screening results.
          </p>
        </header>

        <section className="p-4 rounded-md bg-[#FFFBEB] border border-[#FDE68A] text-[#78350F] text-xs sm:text-sm">
          <strong>Important Notice:</strong> ProofCheck is an AI-assisted preliminary academic
          document screening tool. It is not connected to any official government, examination
          board, or university database and cannot guarantee certificate authenticity.
        </section>

        {/* Part 1: Privacy Practices */}
        <div className="space-y-5">
          <h2 className="text-lg font-semibold text-[#0F2744] border-b border-[#E2E8F0] pb-2">
            Privacy Practices
          </h2>

          <section className="space-y-1.5">
            <h3 className="text-base font-semibold text-[#0F2744]">1. Information Collected</h3>
            <p>
              ProofCheck collects only the information needed to sign you in and run document
              screening:
            </p>
            <ul className="list-disc pl-5 space-y-1">
              <li>
                <strong>Account Details:</strong> Your name, email address, and authentication
                credentials managed for your account session.
              </li>
              <li>
                <strong>Uploaded Documents &amp; Analysis Output:</strong> Academic documents or
                reference samples you upload (PDF, JPG, JPEG, PNG up to 10 MB), selected document
                category and board, OCR extracted text, decoded QR/barcode values, layout check
                summaries, and verification reports.
              </li>
            </ul>
          </section>

          <section className="space-y-1.5">
            <h3 className="text-base font-semibold text-[#0F2744]">
              2. How Your Documents Are Processed
            </h3>
            <p>
              Uploaded documents are processed strictly to perform OCR text extraction, visual and
              structural layout checks, QR/barcode decoding, and comparison against matching
              reference samples. If you explicitly opt in to optional AI Content Analysis before
              running a check, the uploaded image (or rendered PDF pages) is also sent to Reality
              Defender to screen for indicators of AI-generated or manipulated visual content.
              Documents are not used for advertising or unrelated profiling.
            </p>
          </section>

          <section className="space-y-1.5">
            <h3 className="text-base font-semibold text-[#0F2744]">
              3. Storage, Access Control &amp; Deletion
            </h3>
            <p>
              Uploaded files are stored with randomized identifiers in private user-scoped storage
              paths alongside your verification records. Verification history and personal reference
              uploads require valid authentication and are isolated per user account so other users
              cannot view your uploaded files. You can permanently remove any verification document,
              report, or personal reference sample at any time using the Delete controls on the
              Verification Dashboard, Report, or Reference Documents pages.
            </p>
          </section>

          <section className="space-y-1.5">
            <h3 className="text-base font-semibold text-[#0F2744]">4. Technical Security</h3>
            <p>
              ProofCheck validates file types, file signatures, and the 10 MB upload limit on both
              the browser and the server, enforces token-based authentication on protected
              endpoints, and checks document ownership before displaying or deleting records.
            </p>
          </section>
        </div>

        {/* Part 2: Terms of Use */}
        <div className="space-y-5 pt-2">
          <h2 className="text-lg font-semibold text-[#0F2744] border-b border-[#E2E8F0] pb-2">
            Terms of Use
          </h2>

          <section className="space-y-1.5">
            <h3 className="text-base font-semibold text-[#0F2744]">
              1. Acceptable Use &amp; Authorization
            </h3>
            <p>
              Use ProofCheck only for lawful preliminary screening of supported academic documents
              (CBSE and Karnataka State Board 10th Marks Cards, PUC Marks Cards, Degree Semester
              Marks Cards, Course Completion Certificates, and College Identity Cards). Only upload
              documents or reference samples that belong to you or that you are authorized to check.
              Do not upload malicious files, exceed upload restrictions, or attempt unauthorized
              access to other accounts.
            </p>
          </section>

          <section className="space-y-1.5">
            <h3 className="text-base font-semibold text-[#0F2744]">
              2. Limitations of Automated Verification
            </h3>
            <p>
              Automated OCR, visual comparison, QR/barcode reading, and optional AI image screening
              have inherent technical limits and can produce both false positives (genuine documents
              flagged because of poor lighting, blur, skew, compression, or template variations) and
              false negatives (carefully altered documents passing automated checks).
            </p>
          </section>

          <section className="space-y-1.5">
            <h3 className="text-base font-semibold text-[#0F2744]">
              3. Manual Review &amp; No Guarantee of Authenticity
            </h3>
            <p>
              ProofCheck does not guarantee document authenticity. Always verify academic credentials
              directly with the issuing school, examination board, or university before making any
              admissions, employment, or official decision.
            </p>
          </section>
        </div>
      </article>
    </div>
  );
}
