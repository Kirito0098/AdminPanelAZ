export const PASSWORD_MIN_LOCAL_LENGTH = 4

export const PASSWORD_POLICY_HINT =
  'Не короче 4 символов; остальные требования политики безопасности панели проверит сервер.'

/**
 * Единая клиентская проверка нового пароля.
 *
 * Дублировать серверную политику (длина из `MIN_PASSWORD_LENGTH`, буквы и цифры)
 * нельзя: её параметры фронту не отдаются. Локально отсекаем только пустой или
 * очевидно короткий пароль и несовпадение подтверждения — остальное решает
 * сервер и возвращает русский текст ошибки.
 */
export function newPasswordError(value: string, confirm?: string): string | null {
  if (!value) return 'Введите пароль'
  if (value.length < PASSWORD_MIN_LOCAL_LENGTH) {
    return `Пароль должен содержать не менее ${PASSWORD_MIN_LOCAL_LENGTH} символов`
  }
  if (confirm !== undefined && value !== confirm) return 'Пароли не совпадают'
  return null
}
