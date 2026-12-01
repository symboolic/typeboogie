fn main() {
    // i comandi custom sono dichiarati nel manifest dell'app: servono permessi espliciti nelle capability
    // (capabilities/default.json, solo per la finestra «main»)
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(&["engine_send", "open_url"])),
    )
    .expect("build di Tauri");
}
