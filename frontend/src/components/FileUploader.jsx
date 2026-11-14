import React, { useState } from 'react';
import { uploadSops } from '../services/api';
import { UploadCloud, FileType } from 'lucide-react';
import toast from 'react-hot-toast';

const FileUploader = ({ onUploadSuccess }) => {
  const [uploading, setUploading] = useState(false);
  const [isDragging, setIsDragging] = useState(false);


  const handleFileChange = async (e) => {
    let files = [];
    if (e.dataTransfer && e.dataTransfer.files) {
      files = e.dataTransfer.files;
    } else if (e.target && e.target.files) {
      files = e.target.files;
    }

    if (!files.length) return;

    // 1. CAPTURE COUNT EARLY (Prevents the '0' bug)
    const attemptedCount = files.length;

    setIsDragging(false);
    setUploading(true);
    const formData = new FormData();
    for (let file of files) {
      formData.append('files', file);
    }

    const uploadPromise = uploadSops(formData)
      .then((response) => {
        onUploadSuccess(); // Refresh parent list
        if (e.target) e.target.value = null; // Clear input

        // 2. READ THE ACTUAL BACKEND RESULT
        // uploadSops returns the Axios response, so we check response.data.saved
        const savedCount = response?.data?.saved ?? attemptedCount;

        // 3. SMART UX: If it was a duplicate, trigger an error toast
        if (savedCount === 0) {
            throw new Error("File already exists in repository.");
        }

        return `Successfully staged ${savedCount} document(s)`;
      });

    // 4. DYNAMIC TOAST NOTIFICATIONS
    toast.promise(uploadPromise, {
      loading: 'Uploading documents...',
      success: (msg) => msg,
      error: (err) => err.message || 'Upload failed. Ensure they are valid PDF files.'
    });

    try {
      await uploadPromise;
    } catch (err) {
      // Handled by toast
    } finally {
      setUploading(false);
    }
  };

  const handleDragOver = (e) => {
    e.preventDefault();
    setIsDragging(true);
  };
  const handleDragLeave = (e) => {
    e.preventDefault();
    setIsDragging(false);
  };
  const handleDrop = (e) => {
    e.preventDefault();
    handleFileChange(e);
  };

  return (
    <div
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      className={`border-2 border-dashed rounded-xl p-10 text-center transition-all duration-200 relative bg-slate-50 flex flex-col items-center justify-center min-h-[160px]
            ${isDragging ? 'border-indigo-500 bg-indigo-50/50 shadow-inner' : 'border-slate-300 hover:border-slate-400'}
            ${uploading ? 'opacity-70 pointer-events-none' : 'cursor-pointer'}
        `}
    >
      <input
        type="file"
        multiple
        accept=".pdf"
        onChange={handleFileChange}
        className="absolute inset-0 w-full h-full opacity-0 cursor-pointer"
        disabled={uploading}
      />
      <div className={`flex flex-col items-center gap-3 transition-colors ${isDragging ? 'text-indigo-600' : 'text-slate-500'}`}>
        {uploading ? (
          <div className="w-12 h-12 flex items-center justify-center bg-indigo-100 rounded-full mb-2">
            <div className="w-6 h-6 border-2 border-indigo-200 border-t-indigo-600 rounded-full animate-spin" />
          </div>
        ) : (
          <div className={`p-4 rounded-full mb-1 transition-colors ${isDragging ? 'bg-indigo-100' : 'bg-white shadow-sm ring-1 ring-slate-200'}`}>
            <UploadCloud size={32} className={isDragging ? 'text-indigo-600' : 'text-slate-400'} />
          </div>
        )}

        {uploading ? (
          <span className="font-semibold text-indigo-600 tracking-wide">Processing Upload...</span>
        ) : (
          <div className="space-y-1">
            <p className="font-semibold text-slate-700">
              <span className="text-indigo-600">Click to upload</span> or drag and drop
            </p>
            <p className="text-xs text-slate-400 flex items-center justify-center gap-1">
              <FileType size={12} /> PDF documents only
            </p>
          </div>
        )}
      </div>
    </div>
  );
};

export default FileUploader;