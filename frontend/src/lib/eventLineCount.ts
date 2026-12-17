export function eventLineCountLabel(lineCount: number, shownCount: number): string {
  if (lineCount <= 0) return 'Нет событий'
  if (lineCount > shownCount) return `последние ${shownCount} из ${lineCount} строк`
  return `${lineCount} строк`
}
