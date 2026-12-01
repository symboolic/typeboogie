// Typeboogie · shell Tauri: icona nella barra dei menu, finestra del pannello, motore Python come processo figlio.
// Il motore parla JSON per riga (stdout → evento "engine" al pannello; comando "engine_send" → stdin).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::OpenOptions;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;

use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
#[cfg(target_os = "macos")]
use tauri::ActivationPolicy;
use tauri::{AppHandle, Emitter, Manager, RunEvent, WindowEvent};

struct EngineState {
    stdin: Mutex<Option<ChildStdin>>,
    child: Mutex<Option<Child>>,
}

/// Destinazioni che il pannello può aprire nel browser: solo i siti di Symboolic e del progetto.
const ALLOWED_URLS: [&str; 3] = [
    "https://symboolic.com",
    "https://github.com/symboolic/typeboogie",
    "https://github.com/symboolic/typeboogie/releases",
];

/// Pagina di una release del progetto: https://github.com/symboolic/typeboogie/releases/tag/vX.Y.Z (aggiornamento a mano su Windows).
fn is_release_page(url: &str) -> bool {
    let Some(v) = url.strip_prefix("https://github.com/symboolic/typeboogie/releases/tag/v") else { return false };
    let parts: Vec<&str> = v.split('.').collect();
    parts.len() == 3 && parts.iter().all(|p| !p.is_empty() && p.len() <= 4 && p.bytes().all(|b| b.is_ascii_digit()))
}

/// Apre un link nel browser (solo le destinazioni previste).
#[tauri::command]
fn open_url(url: String) -> Result<(), String> {
    if !ALLOWED_URLS.contains(&url.as_str()) && !is_release_page(&url) {
        return Err("link non previsto".into());
    }
    open_https(&url)
}

/// Un comando per il motore: JSON su una riga, di dimensione limitata.
const MAX_ENGINE_LINE: usize = 64 * 1024;

#[cfg(not(target_os = "windows"))]
fn open_https(url: &str) -> Result<(), String> {
    Command::new("/usr/bin/open")
        .arg(url)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// Windows: gestore degli URL del sistema, senza passare l'indirizzo a cmd.exe.
#[cfg(target_os = "windows")]
fn open_https(url: &str) -> Result<(), String> {
    use std::os::windows::ffi::OsStrExt;
    if url.chars().any(char::is_control) {
        return Err("solo link https".into());
    }
    #[link(name = "shell32")]
    extern "system" {
        fn ShellExecuteW(
            hwnd: *mut std::ffi::c_void,
            operation: *const u16,
            file: *const u16,
            parameters: *const u16,
            directory: *const u16,
            show: i32,
        ) -> isize;
    }
    let wide: Vec<u16> = std::ffi::OsStr::new(url)
        .encode_wide()
        .chain(Some(0))
        .collect();
    let result = unsafe {
        ShellExecuteW(
            std::ptr::null_mut(),
            std::ptr::null(),
            wide.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            1,
        )
    };
    if result <= 32 {
        Err(format!("browser non avviato ({result})"))
    } else {
        Ok(())
    }
}

#[tauri::command]
fn engine_send(line: String, state: tauri::State<EngineState>) -> Result<(), String> {
    if line.len() > MAX_ENGINE_LINE || line.contains(['\n', '\r']) {
        return Err("comando non valido".into());
    }
    write_engine(&state, &line)
}

fn write_engine(state: &EngineState, line: &str) -> Result<(), String> {
    let mut guard = state.stdin.lock().map_err(|e| e.to_string())?;
    if let Some(stdin) = guard.as_mut() {
        stdin
            .write_all(line.trim().as_bytes())
            .map_err(|e| e.to_string())?;
        stdin.write_all(b"\n").map_err(|e| e.to_string())?;
        stdin.flush().map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// Motore incluso nel pacchetto, oppure (sviluppo) il Python del repository.
fn engine_command(app: &AppHandle) -> Command {
    if let Ok(res) = app.path().resource_dir() {
        let bundled = res.join("engine").join(if cfg!(target_os = "windows") {
            "keypiano-engine.exe"
        } else {
            "keypiano-engine"
        });
        if bundled.exists() {
            #[cfg(target_os = "windows")]
            {
                // le DLL di FluidSynth stanno accanto al motore
                let mut cmd = Command::new(&bundled);
                if let Some(folder) = bundled.parent() {
                    cmd.current_dir(folder);
                }
                return cmd;
            }
            #[cfg(not(target_os = "windows"))]
            return Command::new(bundled);
        }
    }
    let repo = std::env::var("KEYPIANO_REPO")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../.."));
    let python = if cfg!(target_os = "windows") {
        ".venv/Scripts/python.exe"
    } else {
        ".venv/bin/python"
    };
    let mut cmd = Command::new(repo.join(python));
    cmd.args(["-m", "keypiano.server"])
        .current_dir(&repo)
        .env("PYTHONPATH", &repo)
        .env("HOMEBREW_PREFIX", "/opt/homebrew");
    cmd
}

fn start_engine(app: &AppHandle) {
    let log_path = dirs_log();
    #[cfg(target_os = "windows")]
    if let Some(parent) = log_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let log = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
        .ok();
    let mut cmd = engine_command(app);
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW: niente console per il motore
        cmd.env("PYTHONIOENCODING", "utf-8");
    }
    cmd.env("KEYPIANO_APP_PID", std::process::id().to_string())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(log.map(Stdio::from).unwrap_or_else(Stdio::null));
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            eprintln!("motore non avviato: {e}");
            return;
        }
    };
    let stdout = child.stdout.take().expect("stdout");
    let state = app.state::<EngineState>();
    *state.stdin.lock().unwrap() = child.stdin.take();
    *state.child.lock().unwrap() = Some(child);

    let handle = app.clone();
    std::thread::spawn(move || {
        let mut playing = None::<bool>;
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if line.starts_with("{\"ev\":\"state\"") {
                let now = line.contains("\"playing\":true");
                if playing != Some(now) {
                    playing = Some(now);
                    #[cfg(target_os = "macos")]
                    if let Some(tray) = handle.tray_by_id("main") {
                        let _ = tray.set_title(if now { Some("♪") } else { None });
                    }
                }
                if let Some(item) = handle.try_state::<Mutex<CheckMenuItem<tauri::Wry>>>() {
                    let _ = item
                        .lock()
                        .unwrap()
                        .set_checked(line.contains("\"enabled\":true"));
                }
            } else if line.starts_with("{\"ev\":\"quit\"") {
                handle.exit(0);
            }
            let _ = handle.emit("engine", line);
        }
    });
}

fn dirs_log() -> PathBuf {
    if cfg!(target_os = "windows") {
        return std::env::var_os("LOCALAPPDATA")
            .map(PathBuf::from)
            .unwrap_or_else(std::env::temp_dir)
            .join("Typeboogie/logs/Typeboogie.log");
    }
    let home = std::env::var("HOME").unwrap_or_else(|_| "/tmp".into());
    PathBuf::from(home).join("Library/Logs/KeyPiano.log")
}

fn stop_engine(app: &AppHandle) {
    let state = app.state::<EngineState>();
    let _ = write_engine(&state, "{\"cmd\":\"quit\"}");
    let child = state.child.lock().unwrap().take();
    if let Some(mut child) = child {
        for _ in 0..20 {
            if let Ok(Some(_)) = child.try_wait() {
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(100));
        }
        let _ = child.kill();
    }
}

fn show_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

fn toggle_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        // Windows: una finestra ridotta a icona resta «visibile» ma va riaperta, non nascosta
        let minimized = cfg!(target_os = "windows") && w.is_minimized().unwrap_or(false);
        if w.is_visible().unwrap_or(false) && !minimized && w.is_focused().unwrap_or(false) {
            let _ = w.hide();
        } else if minimized {
            show_window(app);
        } else {
            let _ = w.show();
            let _ = w.set_focus();
        }
    }
}

/// Testi del menu dell'icona: italiano se macOS è in italiano, altrimenti inglese.
fn tr(it: &'static str, en: &'static str) -> &'static str {
    let it_locale = sys_locale::get_locale()
        .map(|l| l.to_lowercase().starts_with("it"))
        .unwrap_or(true);
    if it_locale {
        it
    } else {
        en
    }
}

fn main() {
    let builder = tauri::Builder::default();
    // Windows: un secondo avvio riporta in primo piano la finestra dell'app già aperta
    #[cfg(target_os = "windows")]
    let builder = builder.plugin(tauri_plugin_single_instance::init(|app, _, _| {
        if let Some(window) = app.get_webview_window("main") {
            let _ = window.unminimize();
            let _ = window.show();
            let _ = window.set_focus();
        }
    }));
    let app = builder
        .manage(EngineState {
            stdin: Mutex::new(None),
            child: Mutex::new(None),
        })
        .invoke_handler(tauri::generate_handler![engine_send, open_url])
        .setup(|app| {
            #[cfg(target_os = "macos")]
            app.set_activation_policy(ActivationPolicy::Accessory);

            let show = MenuItem::with_id(
                app,
                "show",
                tr("Apri Typeboogie", "Open Typeboogie"),
                true,
                None::<&str>,
            )?;
            let active = CheckMenuItem::with_id(
                app,
                "active",
                tr("Attivo", "On"),
                true,
                true,
                None::<&str>,
            )?;
            let about = MenuItem::with_id(
                app,
                "about",
                tr("Informazioni su Typeboogie", "About Typeboogie"),
                true,
                None::<&str>,
            )?;
            let quit = MenuItem::with_id(app, "quit", tr("Esci", "Quit"), true, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[
                    &show,
                    &active,
                    &PredefinedMenuItem::separator(app)?,
                    &about,
                    &quit,
                ],
            )?;
            app.manage(Mutex::new(active.clone()));

            let icon_bytes: &[u8] = if cfg!(target_os = "macos") {
                include_bytes!("../icons/tray.png")
            } else {
                include_bytes!("../icons/32x32.png")
            };
            let icon = tauri::image::Image::from_bytes(icon_bytes)?;
            TrayIconBuilder::with_id("main")
                .icon(icon)
                .icon_as_template(cfg!(target_os = "macos"))
                .tooltip("Typeboogie")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, ev| match ev.id().as_ref() {
                    "show" => toggle_window(app),
                    "active" => {
                        let on = app
                            .state::<Mutex<CheckMenuItem<tauri::Wry>>>()
                            .lock()
                            .unwrap()
                            .is_checked()
                            .unwrap_or(true);
                        let _ = write_engine(
                            &app.state::<EngineState>(),
                            &format!("{{\"cmd\":\"set\",\"key\":\"enabled\",\"value\":{on}}}"),
                        );
                    }
                    "about" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                        let _ = app.emit("open-about", ());
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, ev| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = ev
                    {
                        toggle_window(tray.app_handle());
                    }
                })
                .build(app)?;

            start_engine(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            // chiudere la finestra la nasconde: Typeboogie resta nella barra dei menu
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("avvio di Typeboogie");

    app.run(|handle, event| match event {
        RunEvent::Exit => stop_engine(handle),
        // riaperta da Spotlight, Finder o Launchpad mentre è già attiva: mostra il pannello anche se era nascosto
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => show_window(handle),
        _ => {}
    });
}
