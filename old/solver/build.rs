//! Optional A100 kernels. An ordinary Cargo build requires neither CUDA nor a driver.
use std::{env, path::PathBuf, process::Command};

fn run(tool: &mut Command) {
    let status = tool.status().unwrap_or_else(|e| panic!("failed to run {tool:?}: {e}"));
    assert!(status.success(), "build command failed: {tool:?}");
}

fn main() {
    println!("cargo::rustc-check-cfg=cfg(iu_cuda)");
    println!("cargo::rustc-check-cfg=cfg(iu_rust_cuda)");
    println!("cargo::rerun-if-env-changed=IU_CUDA_LAUNCHER");
    for key in ["IU_CUDA", "IU_CUDA_CACHE", "CUDA_HOME", "CXX"] {
        println!("cargo::rerun-if-env-changed={key}");
    }
    for file in ["build.rs", "cuda/model.h", "cuda/slots.h", "cuda/slots.cu", "cuda/compress.cu", "cuda/launch.cpp"] {
        println!("cargo::rerun-if-changed={file}");
    }
    if env::var("IU_CUDA").as_deref() != Ok("1") {
        return;
    }
    let cuda = PathBuf::from(env::var_os("CUDA_HOME").unwrap_or_else(|| "/usr/local/cuda".into()));
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    run(Command::new(cuda.join("bin/nvcc"))
        .args(["--fatbin", "--std=c++17", "-O3", "-arch=sm_80", "cuda/compress.cu", "-o"])
        .arg(out.join("compress.fatbin")));
    let mut slots = Command::new(cuda.join("bin/nvcc"));
    if env::var("IU_CUDA_CACHE").as_deref() == Ok("1") {
        slots.arg("-DIU_CUDA_CACHE=1");
    }
    run(slots
        .args(["--fatbin", "--std=c++17", "-O3", "-arch=sm_80", "cuda/slots.cu", "-o"])
        .arg(out.join("slots.fatbin")));
    let launcher = env::var("IU_CUDA_LAUNCHER").unwrap_or_else(|_| "cpp".into());
    if launcher == "rust" {
        let dir = PathBuf::from(env::var_os("CARGO_MANIFEST_DIR").unwrap())
            .join("../../shared/cuda-launch");
        println!("cargo::rerun-if-changed={}", dir.display());
        println!("cargo::rustc-env=IU_CUDA_SRC={}", dir.display());
        println!("cargo::rustc-cfg=iu_rust_cuda");
        println!("cargo::rustc-cfg=iu_cuda");
        return;
    }
    assert_eq!(launcher, "cpp", "IU_CUDA_LAUNCHER must be cpp or rust");
    run(Command::new(env::var_os("CXX").unwrap_or_else(|| "c++".into()))
        .args(["-std=c++17", "-O3", "-Wall", "-Wextra", "-fPIC", "-fno-exceptions", "-fno-rtti", "-I"])
        .arg(cuda.join("include"))
        .args(["-c", "cuda/launch.cpp", "-o"])
        .arg(out.join("launch.o")));
    run(Command::new("ar").current_dir(&out).args(["crs", "libiu_cuda.a", "launch.o"]));
    println!("cargo::rustc-link-search=native={}", out.display());
    println!("cargo::rustc-link-lib=static=iu_cuda");
    println!("cargo::rustc-link-lib=dl");
    println!("cargo::rustc-link-lib=stdc++");
    println!("cargo::rustc-cfg=iu_cuda");
}
