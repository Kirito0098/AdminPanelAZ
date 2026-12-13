export function staticClosure(distDir: string, roots: string[]): string[]
export function entryChunks(distDir: string, htmlName?: string): string[]
export function eagerChunks(distDir: string): string[]
export function eagerChartChunks(distDir: string): string[]
export function pagesWithChartCode(distDir: string): string[]
export function entryWordLeaks(
  distDir: string,
  options?: { html?: string; assetNames?: 'entry' | 'all' },
): { where: string; word: string }[]
export function entryGateProblems(distDir: string, html?: string): string[]
export function miniAppWordLeaks(distDir: string): { where: string; word: string }[]
export function publicWordLeaks(distDir: string): { where: string; word: string }[]
export function publicAssetFiles(distDir: string): string[]
export function publicGateProblems(distDir: string): string[]
