import { execFile } from "node:child_process";
import { statfs } from "node:fs/promises";
import { cpus, freemem, loadavg, totalmem } from "node:os";
import { promisify } from "node:util";
import { config } from "../config.js";

const run = promisify(execFile);
const GB = 1024 ** 3;

export interface SystemStats {
  memTotalGb: number; memUsedGb: number; memFreeGb: number; swapGb: number;
  /**
   * What a new load can have without anything being compressed or swapped first: free, speculative and purgeable
   * pages, and inactive pages up to the file-backed ones (a file's cached pages are dropped, not written out). The
   * memory governor's "pages" meter; memFreeGb (macOS's own figure) counts what the compressor could squeeze out too,
   * which overstates it when swap is full (2026-12-19: 54 GB "free" with 38.6 of 39 GB swap used, 30 GB by pages).
   */
  pagesAvailGb: number;
  /** Memory the compressor holds (pages occupied by it), and the swap file's size now. */
  compressedGb: number; swapTotalGb: number;
  /** macOS's own reading: 1 normal, 2 warn, 4 critical. */
  pressure: number; diskFreeGb: number; diskTotalGb: number; load1: number; cores: number; chip: string;
}

let chip = "";
export async function systemStats(): Promise<SystemStats> {
  if (process.platform !== "darwin") return portableStats();
  const [vm, swap, pressure, disk] = await Promise.all([
    run("vm_stat").then((r) => r.stdout).catch(() => ""),
    run("sysctl", ["-n", "vm.swapusage"]).then((r) => r.stdout).catch(() => ""),
    run("sysctl", ["-n", "kern.memorystatus_vm_pressure_level"]).then((r) => Number(r.stdout.trim()) || 1).catch(() => 1),
    statfs(config.modelsDir).catch(() => null),
  ]);
  // macOS's own reading of what is available (it counts what the compressor and purging can give back), which is
  // what a new model process really gets; free + inactive pages alone undercount it on a busy Mac.
  const freePct = await run("memory_pressure", ["-Q"]).then((r) => Number(/free percentage: (\d+)%/.exec(r.stdout)?.[1])).catch(() => NaN);
  if (!chip) chip = await run("sysctl", ["-n", "machdep.cpu.brand_string"]).then((r) => r.stdout.trim()).catch(() => cpus()[0]?.model ?? "");
  const page = Number(/page size of (\d+)/.exec(vm)?.[1] ?? 16384);
  const pages = (name: string) => Number(new RegExp(`${name}:\\s+(\\d+)`).exec(vm)?.[1] ?? 0);
  // What a new process can have without paging anything out: free, plus what macOS drops at once (inactive, speculative, purgeable).
  const total = totalmem();
  const pagesFree = (pages("Pages free") + pages("Pages inactive") + pages("Pages speculative") + pages("Pages purgeable")) * page;
  const free = Number.isFinite(freePct) ? Math.max(pagesFree, (total * freePct) / 100) : pagesFree;
  const swapUsed = /used = ([\d.]+)M/.exec(swap)?.[1];
  const swapTotal = /total = ([\d.]+)M/.exec(swap)?.[1];
  const pagesAvail = (pages("Pages free") + pages("Pages speculative") + pages("Pages purgeable") + Math.min(pages("Pages inactive"), pages("File-backed pages"))) * page;
  return {
    memTotalGb: total / GB, memFreeGb: free / GB, memUsedGb: (total - free) / GB,
    swapGb: swapUsed ? Number(swapUsed) / 1024 : 0, pressure,
    pagesAvailGb: pagesAvail / GB, compressedGb: (pages("Pages occupied by compressor") * page) / GB, swapTotalGb: swapTotal ? Number(swapTotal) / 1024 : 0,
    diskFreeGb: disk ? (disk.bavail * disk.bsize) / GB : 0, diskTotalGb: disk ? (disk.blocks * disk.bsize) / GB : 0,
    load1: loadavg()[0], cores: cpus().length, chip,
  };
}

/**
 * Elsewhere (a Windows or Linux node): what Node itself knows. Memory pressure is not measured (1); on a machine whose
 * models run on a GPU, the memory budget is its VRAM, which the installer sets (MUX_MEMORY_BUDGET_GB).
 */
async function portableStats(): Promise<SystemStats> {
  const disk = await statfs(config.modelsDir).catch(() => null);
  const total = totalmem(), free = freemem();
  return {
    memTotalGb: total / GB, memFreeGb: free / GB, memUsedGb: (total - free) / GB, swapGb: 0, pressure: 1,
    pagesAvailGb: free / GB, compressedGb: 0, swapTotalGb: 0,
    diskFreeGb: disk ? (disk.bavail * disk.bsize) / GB : 0, diskTotalGb: disk ? (disk.blocks * disk.bsize) / GB : 0,
    load1: loadavg()[0], cores: cpus().length, chip: cpus()[0]?.model?.trim() ?? "",
  };
}

/** Resident memory of processes by pid, in GB (`ps` RSS; Metal buffers of mmapped weights count when touched). */
export async function rssGb(pids: number[]): Promise<Record<number, number>> {
  if (!pids.length) return {};
  const out = await run("ps", ["-o", "pid=,rss=", "-p", pids.join(",")]).then((r) => r.stdout).catch(() => "");
  const res: Record<number, number> = {};
  for (const line of out.trim().split("\n")) {
    const [pid, rss] = line.trim().split(/\s+/).map(Number);
    if (pid) res[pid] = (rss * 1024) / GB;
  }
  return res;
}
