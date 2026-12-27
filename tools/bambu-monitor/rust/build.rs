use std::{env, path::PathBuf, process::Command};

fn find_windres() -> Option<String> {
    if let Ok(w) = env::var("WINDRES") {
        if !w.is_empty() && Command::new(&w).arg("--version").output().is_ok() { return Some(w); }
    }
    for cand in ["windres", "x86_64-w64-mingw32-windres"] {
        if Command::new(cand).arg("--version").output().is_ok() { return Some(cand.to_string()); }
    }
    let known = r"C:\Program Files\ANSYS Inc\v251\AnsysEM\common\MinGW\bin\windres.exe";
    if PathBuf::from(known).exists() { return Some(known.to_string()); }
    None
}

fn main() {
    println!("cargo:rerun-if-changed=resource.rc");
    println!("cargo:rerun-if-changed=bambu.ico");
    let target = env::var("TARGET").unwrap_or_default();
    if !target.contains("windows") { return; }
    let Some(windres) = find_windres() else {
        println!("cargo:warning=windres not found; exe will build but without an embedded icon");
        return;
    };
    let out_dir = PathBuf::from(env::var("OUT_DIR").unwrap());
    let obj = out_dir.join("resource.o");
    let obj_str = obj.to_string_lossy().to_string();
    let rc = if PathBuf::from("resource.rc").exists() { "resource.rc".to_string() } else { "windows/resource.rc".to_string() };
    let rc_abs = env::current_dir().map(|c| c.join(&rc)).unwrap_or_else(|_| PathBuf::from(&rc));
    let out = Command::new(&windres)
        .arg("--input").arg(&rc_abs)
        .arg("--output").arg(&obj_str)
        .arg("--output-format").arg("coff")
        .output();
    match out {
        Ok(o) if o.status.success() => { println!("cargo:rustc-link-arg={}", obj_str); }
        Ok(o) => { println!("cargo:warning=windres failed: {}", String::from_utf8_lossy(&o.stderr)); }
        Err(e) => { println!("cargo:warning=failed to run windres: {}", e); }
    }
}
