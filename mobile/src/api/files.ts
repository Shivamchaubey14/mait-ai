/**
 * Fetching a file the API builds — an export — and handing it to the phone's share sheet.
 *
 * These endpoints need the bearer token, so a plain link would arrive unauthenticated. And a
 * phone has no Downloads folder an app can write to without asking: the share sheet is where
 * an admin already chooses Drive, Files, WhatsApp or Excel, so that is where the file goes.
 */

import { File, Paths } from 'expo-file-system';
import * as Sharing from 'expo-sharing';

import { apiBaseUrl } from '@/config/env';

/** The exports are Excel workbooks, so a member code keeps its leading zero. */
export const XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

/** Download `path` (relative to the API root) into the cache and open the share sheet on it. */
export async function downloadAndShare(
  path: string,
  fileName: string,
  mimeType: string,
  accessToken: string,
): Promise<void> {
  const target = new File(Paths.cache, fileName);
  const file = await File.downloadFileAsync(`${apiBaseUrl()}${path}`, target, {
    headers: {
      Authorization: `Bearer ${accessToken}`,
      // Through a tunnel, ngrok answers anything without this with an HTML interstitial — a
      // page of HTML saved as ai-events.xlsx.
      'ngrok-skip-browser-warning': 'true',
    },
    idempotent: true,
  });
  if (await Sharing.isAvailableAsync()) {
    await Sharing.shareAsync(file.uri, { mimeType, dialogTitle: fileName });
  }
}

/** One file picked on the phone, ready to go up as a multipart part. */
export interface PickedFile {
  uri: string;
  name: string;
  mimeType?: string | null;
}

export interface FileResult {
  ok: boolean;
  status: number;
  /** The JSON the server put in the summary header (decoded), or null. */
  summary: Record<string, unknown> | null;
  /** Where the returned file was saved on the phone, to share from. */
  fileUri: string | null;
  fileName: string;
  /** The server's own words when it refused. */
  problem: string | null;
}

/**
 * Upload files and get a file back — the SUGAM compiler and the SAP sale generator.
 *
 * The answer is the built workbook/ZIP itself, with a JSON summary of what happened in a header
 * (`X-Sugam-Summary`, `X-Sap-Summary`), exactly as the portal reads it. The file is written to
 * the phone's cache so the screen can offer it to the share sheet (Drive, WhatsApp, Excel…).
 */
export async function uploadForFile(
  path: string,
  fields: Record<string, string>,
  files: { field: string; file: PickedFile }[],
  summaryHeader: string,
  fallbackName: string,
  accessToken: string,
): Promise<FileResult> {
  const form = new FormData();
  Object.entries(fields).forEach(([key, value]) => form.append(key, value));
  files.forEach(({ field, file }) =>
    form.append(field, {
      uri: file.uri,
      name: file.name,
      type: file.mimeType || XLSX_MIME,
    } as unknown as Blob),
  );
  const response = await fetch(`${apiBaseUrl()}${path}`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${accessToken}`,
      'ngrok-skip-browser-warning': 'true',
    },
    body: form,
  });

  if (!response.ok) {
    let problem: string | null = null;
    try {
      const body = (await response.json()) as Record<string, unknown>;
      const detail = body.detail ?? body.error;
      if (typeof detail === 'string') {
        problem = detail;
      } else if (body.errors && typeof body.errors === 'object') {
        problem = Object.values(body.errors as Record<string, string[]>)
          .flat()
          .join(' ');
      }
    } catch {
      problem = null;
    }
    return {
      ok: false,
      status: response.status,
      summary: null,
      fileUri: null,
      fileName: fallbackName,
      problem,
    };
  }

  let summary: Record<string, unknown> | null = null;
  const header = response.headers.get(summaryHeader);
  if (header) {
    try {
      summary = JSON.parse(decodeURIComponent(header)) as Record<string, unknown>;
    } catch {
      summary = null;
    }
  }
  const disposition = response.headers.get('Content-Disposition') || '';
  const match = /filename="?([^"]+)"?/.exec(disposition);
  const fileName = match?.[1] ?? fallbackName;
  const bytes = new Uint8Array(await response.arrayBuffer());
  const target = new File(Paths.cache, fileName);
  if (target.exists) {
    target.delete();
  }
  target.create();
  target.write(bytes);
  return {
    ok: true,
    status: response.status,
    summary,
    fileUri: target.uri,
    fileName,
    problem: null,
  };
}

/** Offer a file already on the phone to the share sheet. */
export async function shareFile(uri: string, mimeType: string, title: string): Promise<void> {
  if (await Sharing.isAvailableAsync()) {
    await Sharing.shareAsync(uri, { mimeType, dialogTitle: title });
  }
}
