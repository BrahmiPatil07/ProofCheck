import { useEffect, useState } from "react";
import { fetchAuthenticatedBlobUrl } from "../api/client";

export default function ProtectedImage({ src, alt, className = "" }) {
  const [blobUrl, setBlobUrl] = useState(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    if (!src) {
      setBlobUrl(null);
      return;
    }
    let active = true;
    let objectUrl = null;
    setError(false);

    fetchAuthenticatedBlobUrl(src)
      .then((url) => {
        if (active) {
          objectUrl = url;
          setBlobUrl(url);
        } else {
          URL.revokeObjectURL(url);
        }
      })
      .catch(() => {
        if (active) setError(true);
      });

    return () => {
      active = false;
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
      }
    };
  }, [src]);

  if (!src) return null;
  if (error) {
    return (
      <div className="p-4 border border-[#E2E8F0] rounded-md bg-[#F8FAFC] text-xs text-[#64748B]">
        Unable to load preview image.
      </div>
    );
  }
  if (!blobUrl) {
    return (
      <div className="p-6 border border-[#E2E8F0] rounded-md bg-[#F8FAFC] text-xs text-[#64748B]">
        Loading document image...
      </div>
    );
  }

  return <img src={blobUrl} alt={alt} className={className} />;
}
