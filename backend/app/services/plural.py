"""Русское склонение по числу (во фронтенде — frontend/src/lib/plural.ts)."""

NODES = ("узел", "узла", "узлов")
ON_NODES = ("узле", "узлах", "узлах")
FILES = ("файл", "файла", "файлов")
CLIENTS = ("клиент", "клиента", "клиентов")


def plural_ru(count: int, forms: tuple[str, str, str]) -> str:
    """``5, FILES`` → «5 файлов»."""
    tail = abs(int(count)) % 100
    if 11 <= tail <= 14:
        form = forms[2]
    elif tail % 10 == 1:
        form = forms[0]
    elif 2 <= tail % 10 <= 4:
        form = forms[1]
    else:
        form = forms[2]
    return f"{count} {form}"
