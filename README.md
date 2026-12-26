# ASCII Studio

[![CI](https://github.com/OWNER/ascii-studio/actions/workflows/build.yml/badge.svg)](https://github.com/OWNER/ascii-studio/actions/workflows/build.yml)
[![Download AppImage](https://img.shields.io/badge/download-ASCII--Studio.AppImage-orange?logo=linux)](https://github.com/OWNER/ascii-studio/releases/latest)

**ASCII Studio** — приложение для Linux (AppImage), которое превращает любые
картинки и видео в ASCII-арт: готовую картинку или анимированное видео.
Встроенный редактор позволяет накладывать собственный текст поверх ASCII-полотна,
а результаты сохраняются в PNG, JPEG, BMP, WEBP, TIFF, TXT, ANSI, HTML, MP4, MKV,
WebM, AVI и GIF.

---

## ✨ Возможности

* **Изображения → ASCII**: JPG, JPEG, PNG, BMP, GIF, WEBP, TIFF, PPM и др.
* **Видео → ASCII**: MP4, MKV, AVI, MOV, WEBM, FLV, WMV, MPEG, OGv, 3GP
  (декодирование через `ffmpeg`, который встроен в AppImage).
* **7 наборов символов** + свой собственный набор (Standard, Classic, Blocks,
  Detailed, Simple, Binary, Braille-ish).
* **Гибкая конвертация**: ширина в символах (20–400), соотношение сторон
  символов, яркость / контраст / инверсия, авто-контраст, сэмплирование
  (среднее по блоку или доминирующий пиксель), цветовые режимы
  (монохром / оттенок серого / цвет оригинала / градиент).
* **Встроенный редактор текста**: неограниченное число текстовых слоёв —
  позиция, размер шрифта, цвет, обводка, выравнивание, прозрачность;
  слои можно добавлять, удалять, перемещать и редактировать на лету.
* **Предпросмотр** с проигрыванием видео, покадровой перемоткой и ползунком.
* **Экспорт**:
  * Картинки: `PNG`, `JPEG`, `BMP`, `WEBP`, `TIFF`
  * Текст: `TXT` (чистый ASCII), `ANSI` (цвет), `HTML` (страница с `<pre>`)
  * Видео: `MP4`, `MKV`, `WEBM`, `AVI`, `GIF`
* **Пакетный режим** из командной строки (без GUI).

## 📦 Установка (Linux)

1. Скачайте `ASCII-Studio-x86_64.AppImage` со страницы
   [Releases](https://github.com/OWNER/ascii-studio/releases/latest).
2. Сделайте файл исполняемым и запустите:

   ```bash
   chmod +x ASCII-Studio-x86_64.AppImage
   ./ASCII-Studio-x86_64.AppImage
   ```

> AppImage не требует установки: все зависимости (Python, PyQt6, Pillow, NumPy,
> ffmpeg) уже упакованы внутри. Работает на дистрибутивах с glibc ≥ 2.28
> (Ubuntu 20.04+, Debian 10+, Fedora 33+, Arch, openSUSE Leap 15+).
> Если Fusion GTK-тема отсутствует, добавьте `--appimage-extract-and-run`.

## 🚀 Быстрый старт

1. **Файл → Открыть** (`Ctrl+O`) — выберите картинку или видео.
2. Настройте параметры слева: ширину, набор символов, яркость/контраст, цвета.
3. Вкладка **«Текст»** → «Добавить слой» → впишите свой текст, задайте
   позицию, размер и цвет. Текст накладывается поверх ASCII-полотна.
4. Нажмите **Сохранить…** и выберите формат.

## 💻 CLI (пакетная обработка)

```bash
python -m ascii_studio.core input.jpg out.png --cols 120 --charset Blocks
python -m ascii_studio.core video.mp4 ascii.mp4 --cols 100 --no-color
```

Аргументы: `input`, `output`, `--cols` (ширина в символах),
`--charset` (имя набора символов), `--no-color`.

## 🛠️ Сборка AppImage из исходников

```bash
git clone https://github.com/OWNER/ascii-studio.git
cd ascii-studio
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt PyInstaller appimagetool

# Положите статический ffmpeg в vendor/ (или укажите путь через FFMPEG_PATH)
./build_appimage.sh            # -> dist/ASCII-Studio-x86_64.AppImage
```

Готовый бинарник собирается автоматически в **GitHub Actions**: при пуше тега
`v*` workflow [`build.yml`](.github/workflows/build.yml) собирает AppImage и
прикрепляет его к Release.

## ⌨️ Горячие клавиши

| Клавиша | Действие |
| --- | --- |
| `Ctrl+O` | Открыть файл |
| `Ctrl+S` | Сохранить результат |
| `Space` | Плей / пауза предпросмотра |
| `←` / `→` | Предыдущий / следующий кадр |
| `F5` | Пересчитать ASCII |

## 📄 Лицензия

MIT — см. [LICENSE](LICENSE).
