"use client";

import React, { useRef, useState } from "react";
import { Camera, Upload } from "lucide-react";

interface UploadZoneProps {
  isUploading: boolean;
  onUploadFile: (file: File) => Promise<void>;
}

export function UploadZone({ isUploading, onUploadFile }: UploadZoneProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [isDragging, setIsDragging] = useState(false);

  const handleFiles = async (files: FileList | null) => {
    const first = files?.[0];
    if (!first) return;
    await onUploadFile(first);
    if (inputRef.current) {
      inputRef.current.value = "";
    }
  };

  return (
    <section
      aria-label="Upload German letter"
      className={`dropzone ${isDragging ? "dropzone-active" : ""}`}
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragging(true);
      }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={async (e) => {
        e.preventDefault();
        setIsDragging(false);
        await handleFiles(e.dataTransfer.files);
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <span
          style={{
            width: 38,
            height: 38,
            borderRadius: 10,
            backgroundColor: "var(--bg-subtle)",
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            color: "var(--accent-primary)",
          }}
        >
          <Camera size={19} aria-hidden="true" />
        </span>
        <div>
          <div style={{ fontWeight: 600, fontSize: 15 }}>
            Upload a photo or scan of a German letter
          </div>
          <div style={{ color: "var(--text-secondary)", fontSize: 13 }}>
            Supports JPEG, PNG, WebP, or PDF up to 20 MB. EXIF camera GPS data is stripped automatically.
          </div>
        </div>
      </div>

      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <input
          ref={inputRef}
          type="file"
          accept="image/jpeg,image/png,image/webp,application/pdf"
          capture="environment"
          aria-label="Choose German letter file"
          style={{ display: "none" }}
          onChange={(e) => void handleFiles(e.target.files)}
        />
        <button
          type="button"
          className="btn btn-primary"
          disabled={isUploading}
          onClick={() => inputRef.current?.click()}
        >
          <Upload size={15} aria-hidden="true" />
          {isUploading ? "Uploading..." : "Select Letter File"}
        </button>
      </div>
    </section>
  );
}
