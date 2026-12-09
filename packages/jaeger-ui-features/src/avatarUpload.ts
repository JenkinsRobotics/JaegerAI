export interface AvatarRecord {
  avatar?: {
    mode?: "3d_vrm" | "2d_character" | "rive";
    display_name?: string;
    asset_sha?: string | null;
  };
  asset?: { uri?: string; format?: string; name?: string } | null;
  live?: { emotion?: string; intensity?: number; state?: string; amplitude?: number };
}

interface UploadedAsset {
  name: string;
  format: string;
  sha256: string;
}

async function avatarWrite<T>(path: string, method: string, body: object, fallback: string): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const result = await response.json().catch(() => null);
  if (!response.ok || !result || result.ok === false) throw new Error(result?.error || fallback);
  return result;
}

export async function uploadAvatar(baseUrl: string, file: File) {
  const data = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Could not read the avatar file."));
    reader.readAsDataURL(file);
  });
  const { asset } = await avatarWrite<{asset?: UploadedAsset}>(`${baseUrl}/v1/avatars/assets`, "POST",
    { name: file.name, data_base64: data }, "Avatar upload failed.");
  if (!asset?.sha256 || typeof asset.format !== "string" || typeof asset.name !== "string") {
    throw new Error("Gateway did not confirm the avatar upload.");
  }
  const mode = asset.format === "vrm" || asset.format === "glb" ? "3d_vrm" : "2d_character";
  const record = await avatarWrite<AvatarRecord>(`${baseUrl}/v1/avatars/jaeger`, "PUT",
    { asset_sha: asset.sha256, mode, display_name: "Jaeger" }, "Avatar activation failed.");
  if (record.avatar?.asset_sha !== asset.sha256 || record.avatar.mode !== mode) {
    throw new Error("Gateway did not confirm avatar activation.");
  }
  return { record, asset };
}
