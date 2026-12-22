export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024; // 10 MB

export const DOCUMENT_TYPES = [
  { key: "10th_marks_card", label: "10th Marks Card (SSLC / CBSE)", requiresBoard: true },
  { key: "puc_marks_card", label: "PUC Marks Card", requiresBoard: false },
  { key: "degree_semester_marks_card", label: "Degree Semester Marks Card", requiresBoard: false },
  { key: "course_completion_certificate", label: "Course Completion Certificate", requiresBoard: false },
  { key: "college_identity_card", label: "College Identity Card", requiresBoard: false },
];

export const TENTH_BOARDS = [
  {
    key: "karnataka_state_board",
    label: "Karnataka State Board SSLC Marks Card",
    shortLabel: "Karnataka State Board",
  },
  {
    key: "cbse",
    label: "CBSE 10th Marks Card",
    shortLabel: "CBSE Board",
  },
];

const ALLOWED_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png"];
const ALLOWED_MIME_TYPES = new Set([
  "application/pdf",
  "image/jpeg",
  "image/pjpeg",
  "image/png",
]);

export function validateSelectedFile(file) {
  if (!file) {
    return "Please select a document file to upload.";
  }
  const lowerName = file.name.toLowerCase();
  const hasValidExt = ALLOWED_EXTENSIONS.some((ext) => lowerName.endsWith(ext));
  if (!hasValidExt) {
    return "Unsupported file format. Please upload a PDF, JPG, JPEG, or PNG file.";
  }
  if (file.type && !ALLOWED_MIME_TYPES.has(file.type.toLowerCase())) {
    return `Unexpected file MIME type (${file.type}). Allowed formats: PDF, JPG, JPEG, PNG.`;
  }
  if (file.size === 0) {
    return "The selected file is empty.";
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    return `File size (${formatFileSize(file.size)}) exceeds the 10 MB maximum limit.`;
  }
  return null;
}

export function formatFileSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatTimestamp(isoString) {
  try {
    return new Date(isoString).toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return isoString;
  }
}

export function formatDateOnly(isoString) {
  if (!isoString) return "";
  try {
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) return isoString;
    return parsed.toLocaleDateString("en-GB", {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  } catch {
    return isoString;
  }
}
