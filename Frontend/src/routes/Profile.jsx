import React, { useEffect, useMemo, useState } from "react";
import { ImagePlus, Loader2, Save, Trash2, UserRound } from "lucide-react";
import { createAvatarUploadAuth, removeAvatar, saveAvatar, updateProfile } from "../auth";
import { useProfile } from "../auth/ProfileContext";
import ProfileAvatar from "../components/brand/ProfileAvatar";
import { Button } from "../components/ui/Button";
import { Field } from "../components/ui/Field";
import { Input } from "../components/ui/Input";
import { useToast } from "../components/ui/Toast";

const MAX_IMAGE_SIZE = 5 * 1024 * 1024;
const ALLOWED_TYPES = ["image/jpeg", "image/png", "image/webp"];

function uploadToImageKit(file, auth, onProgress) {
  return new Promise((resolve, reject) => {
    const body = new FormData();
    body.append("file", file);
    body.append("fileName", auth.file_name);
    body.append("publicKey", auth.public_key);
    body.append("signature", auth.signature);
    body.append("expire", String(auth.expire));
    body.append("token", auth.token);
    body.append("folder", "/dentora/avatars");
    body.append("useUniqueFileName", "false");
    body.append("checks", '"file.size" <= "5MB" AND "file.mime" IN ["image/jpeg","image/png","image/webp"]');

    const request = new XMLHttpRequest();
    request.open("POST", "https://upload.imagekit.io/api/v1/files/upload");
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    request.onload = () => {
      let result;
      try { result = JSON.parse(request.responseText); } catch (_error) { result = null; }
      if (request.status >= 200 && request.status < 300 && result?.fileId) resolve(result);
      else reject(new Error(result?.message || "ImageKit could not upload this image. Please try again."));
    };
    request.onerror = () => reject(new Error("Image upload failed. Check your connection and try again."));
    request.ontimeout = () => reject(new Error("Image upload timed out. Please try again."));
    request.timeout = 30000;
    request.send(body);
  });
}

export default function Profile() {
  const { profile, profileLoading, refreshProfile, setProfile } = useProfile();
  const { add } = useToast();
  const [fullName, setFullName] = useState("");
  const [savingName, setSavingName] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState("");
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState("");
  const canEditName = profile?.role === "PATIENT" || profile?.role === "DOCTOR";

  useEffect(() => {
    setFullName(profile?.full_name || "");
  }, [profile?.full_name]);

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  const createdLabel = useMemo(() => {
    if (!profile?.created_at) return "—";
    const date = new Date(profile.created_at);
    return Number.isNaN(date.getTime()) ? "—" : date.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
  }, [profile?.created_at]);

  const chooseImage = (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setError("");
    setSelectedFile(null);
    setPreviewUrl("");
    if (!ALLOWED_TYPES.includes(file.type)) {
      setError("Choose a JPEG, PNG, or WebP image.");
      return;
    }
    if (file.size > MAX_IMAGE_SIZE) {
      setError("Profile pictures must be 5 MB or smaller.");
      return;
    }
    setSelectedFile(file);
    setPreviewUrl(URL.createObjectURL(file));
  };

  const saveName = async (event) => {
    event.preventDefault();
    if (!fullName.trim()) {
      setError("Full name cannot be blank.");
      return;
    }
    setSavingName(true);
    setError("");
    try {
      const updated = await updateProfile({ full_name: fullName.trim() });
      setProfile(updated);
      add({ title: "Profile updated", message: "Your name has been saved.", variant: "success" });
    } catch (err) {
      setError(err.message || "Could not update your profile.");
    } finally {
      setSavingName(false);
    }
  };

  const uploadImage = async () => {
    if (!selectedFile) return;
    setUploading(true);
    setUploadProgress(0);
    setError("");
    try {
      const auth = await createAvatarUploadAuth(selectedFile.type);
      const uploaded = await uploadToImageKit(selectedFile, auth, setUploadProgress);
      const updated = await saveAvatar(uploaded.fileId, auth.token);
      setProfile(updated);
      setSelectedFile(null);
      setPreviewUrl("");
      add({ title: "Profile picture updated", message: "Your new picture is now on your profile.", variant: "success" });
    } catch (err) {
      setError(err.message || "Could not upload this image. Please try again.");
    } finally {
      setUploading(false);
    }
  };

  const clearImage = async () => {
    if (!window.confirm("Remove your profile picture?")) return;
    setRemoving(true);
    setError("");
    try {
      const updated = await removeAvatar();
      setProfile(updated);
      setSelectedFile(null);
      setPreviewUrl("");
      add({ title: "Profile picture removed", message: "Your initials will appear in the navigation.", variant: "success" });
    } catch (err) {
      setError(err.message || "Could not remove your profile picture.");
    } finally {
      setRemoving(false);
    }
  };

  if (profileLoading && !profile) {
    return <div className="mx-auto max-w-4xl px-4 py-12 text-center text-sm text-muted"><Loader2 className="mr-2 inline animate-spin" size={16} />Loading your profile…</div>;
  }
  if (!profile) {
    return (
      <div className="mx-auto max-w-xl px-4 py-12 text-center">
        <div role="alert" className="rounded-2xl border border-danger/25 bg-danger-soft p-6 text-sm text-danger">Your profile could not be loaded.</div>
        <Button className="mt-4" onClick={() => refreshProfile().catch(() => null)}>Try again</Button>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8">
      <div className="mb-7">
        <span className="inline-flex items-center gap-2 rounded-full bg-primary-soft px-3 py-1 text-xs font-semibold text-primary"><UserRound size={14} />Account</span>
        <h1 className="mb-1 mt-3 font-display text-3xl font-bold tracking-tight text-ink">Your profile</h1>
        <p className="m-0 text-sm text-muted">Manage the details and picture associated with your Dentora account.</p>
      </div>

      {error && <div role="alert" className="mb-5 rounded-xl border border-danger/25 bg-danger-soft px-4 py-3 text-sm font-medium text-danger">{error}</div>}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1.15fr)_minmax(280px,0.85fr)]">
        <section className="rounded-3xl border border-border bg-surface p-5 shadow-[var(--shadow-sm)] sm:p-7">
          <h2 className="m-0 font-display text-lg font-bold text-ink">Profile picture</h2>
          <p className="mb-6 mt-1 text-sm text-muted">Choose a JPEG, PNG, or WebP image up to 5 MB.</p>
          <div className="flex flex-col items-center gap-5 sm:flex-row sm:items-start">
            <ProfileAvatar profile={previewUrl ? { ...profile, avatar_url: previewUrl } : profile} size="lg" />
            <div className="flex w-full flex-col gap-3">
              {selectedFile && <p className="m-0 break-all text-sm font-medium text-ink">Preview: {selectedFile.name}</p>}
              <label className="btn btn-secondary inline-flex min-h-[44px] cursor-pointer items-center justify-center gap-2 rounded-xl px-4 text-sm font-semibold">
                <ImagePlus size={17} />{selectedFile ? "Choose another image" : "Choose image"}
                <input className="sr-only" type="file" accept="image/jpeg,image/png,image/webp" onChange={chooseImage} />
              </label>
              {selectedFile && <Button type="button" loading={uploading} onClick={uploadImage}>Upload and save picture</Button>}
              {selectedFile && !uploading && <button type="button" className="text-sm font-semibold text-muted underline" onClick={() => { setSelectedFile(null); setPreviewUrl(""); setError(""); }}>Cancel selection</button>}
              {profile?.avatar_url && !selectedFile && <Button type="button" variant="ghost" loading={removing} onClick={clearImage}><Trash2 size={16} />Remove picture</Button>}
              {uploading && (
                <div aria-live="polite">
                  <div className="mb-1 flex justify-between text-xs text-muted"><span>Uploading image</span><span>{uploadProgress}%</span></div>
                  <progress className="h-2 w-full accent-primary" max="100" value={uploadProgress} aria-label="Image upload progress" />
                </div>
              )}
            </div>
          </div>
        </section>

        <section className="rounded-3xl border border-border bg-surface p-5 shadow-[var(--shadow-sm)] sm:p-7">
          <h2 className="m-0 font-display text-lg font-bold text-ink">Account information</h2>
          <form className="mt-5 flex flex-col gap-4" onSubmit={saveName}>
            {canEditName && (
              <Field label="Full name" htmlFor="profile-name">
                <Input id="profile-name" value={fullName} onChange={(event) => setFullName(event.target.value)} maxLength={200} autoComplete="name" />
              </Field>
            )}
            <Field label="Email address" htmlFor="profile-email">
              <Input id="profile-email" value={profile?.email || ""} readOnly aria-readonly="true" />
            </Field>
            <Field label="Account role" htmlFor="profile-role">
              <Input id="profile-role" value={profile?.role || ""} readOnly aria-readonly="true" />
            </Field>
            <div className="rounded-xl bg-surface-soft px-3.5 py-3 text-sm">
              <div className="text-xs font-medium text-muted">Account created</div>
              <div className="mt-1 font-semibold text-ink">{createdLabel}</div>
            </div>
            {canEditName && <Button type="submit" loading={savingName} disabled={fullName.trim() === (profile?.full_name || "")}><Save size={16} />Save changes</Button>}
          </form>
        </section>
      </div>
    </div>
  );
}
