fn main() {
    println!("cargo:rerun-if-changed=ui"); // the page is built into the program
    tauri_build::build()
}
