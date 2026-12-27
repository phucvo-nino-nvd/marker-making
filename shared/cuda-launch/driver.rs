// Linux CUDA Driver API. No CUDA link dependency and no context across GPU leases.
// The two solvers share this file. Only the code using IU_CUDA_LAUNCHER=rust
// includes it. Driver handles never cross threads or survive their module.
use std::ffi::{CStr, c_char, c_int, c_void};
use std::ptr::{NonNull, null_mut};
use std::time::Instant;

type Handle = *mut c_void;
pub(crate) type Address = u64;
pub(crate) type Status<T> = Result<T, (i32, i32)>;
pub(crate) const INVALID: (i32, i32) = (-5, 0);
pub(crate) const TIMEOUT: (i32, i32) = (-4, 0);
pub(crate) const MAX_BYTES: usize = 160 << 20;

#[link(name = "dl")]
unsafe extern "C" {
    fn dlopen(file: *const c_char, mode: c_int) -> Handle;
    fn dlsym(lib: Handle, name: *const c_char) -> Handle;
    fn dlclose(lib: Handle) -> c_int;
}
struct Library(NonNull<c_void>);
impl Drop for Library {
    fn drop(&mut self) {
        unsafe {
            dlclose(self.0.as_ptr());
        }
    }
}

// The signatures are the driver ABI, including size_t arguments on 64-bit hosts.
// Resolve everything before acquiring device memory. A missing v2 symbol
// disables the proposal rather than trying a different driver ABI.
macro_rules! driver {
    ($($name:ident($($arg:ty),*)),+ $(,)?) => {
        #[allow(non_snake_case)]
        struct Api {
            $($name: unsafe extern "C" fn($($arg),*) -> c_int,)+
            _lib: Library,
        }
        impl Api {
            fn load() -> Status<Self> {
                let handle = unsafe { dlopen(c"libcuda.so.1".as_ptr(), 2) }; // RTLD_NOW | RTLD_LOCAL
                let lib = Library(NonNull::new(handle).ok_or((-1,0))?);
                Ok(Self {
                    $($name: {
                        let symbol = concat!(stringify!($name), "\0");
                        let p = unsafe { dlsym(handle, symbol.as_ptr().cast()) };
                        if p.is_null() { return Err((-1,0)); }
                        unsafe { std::mem::transmute::<Handle,unsafe extern "C" fn($($arg),*) -> c_int>(p) }
                    },)+
                    _lib: lib,
                })
            }
        }
    }
}
driver! {
    cuInit(u32), cuDeviceGetCount(*mut i32), cuDeviceGet(*mut i32,i32),
    cuDeviceGetUuid_v2(*mut [u8;16],i32),
    cuCtxCreate_v2(*mut Handle,u32,i32), cuCtxDestroy_v2(Handle),
    cuMemGetInfo_v2(*mut usize,*mut usize), cuModuleLoadData(*mut Handle,*const u8),
    cuModuleGetFunction(*mut Handle,Handle,*const c_char),
    cuMemAlloc_v2(*mut Address,usize), cuMemFree_v2(Address),
    cuMemsetD8_v2(Address,u8,usize),
    cuMemcpyHtoD_v2(Address,*const c_void,usize),
    cuMemcpyDtoH_v2(*mut c_void,Address,usize),
    cuLaunchKernel(Handle,u32,u32,u32,u32,u32,u32,u32,Handle,*mut Handle,*mut Handle),
    cuCtxSynchronize(),
}

#[track_caller]
fn check(code: i32) -> Status<()> {
    if code == 0 {
        Ok(())
    } else {
        Err((code, std::panic::Location::caller().line() as i32))
    }
}

pub(crate) fn elapsed(start: Instant) -> f32 {
    start.elapsed().as_secs_f32() * 1000.0
}

/// Lay out a single contiguous workspace. The CUDA kernels use byte-aligned
/// sub-buffers with the same order as model.h / slots.h.
#[derive(Default)]
pub(crate) struct Arena {
    pub bytes: usize,
}
impl Arena {
    pub fn reserve<T>(&mut self, count: usize) -> Status<Address> {
        let offset = self.bytes;
        let len = size_of::<T>().checked_mul(count).ok_or(INVALID)?;
        self.bytes = offset
            .checked_add(len)
            .and_then(|x| x.checked_add(255))
            .ok_or(INVALID)?
            & !255;
        Ok(offset as Address)
    }
}

pub(crate) struct Session {
    api: Api,
    ctx: Handle,
    module: Handle,
    base: Address,
    bytes: usize,
}
impl Drop for Session {
    fn drop(&mut self) {
        unsafe {
            if self.base != 0 {
                (self.api.cuMemFree_v2)(self.base);
            }
            if !self.ctx.is_null() {
                (self.api.cuCtxDestroy_v2)(self.ctx);
            }
        }
    }
}
impl Session {
    /// The caller holds a device lease. image is the embedded, aligned fatbin.
    pub unsafe fn open(
        image: *const u8,
        expected: &[u8; 16],
        bytes: usize,
        start: Instant,
        budget: f32,
    ) -> Status<Self> {
        if image.is_null() || bytes == 0 || bytes > MAX_BYTES || !budget.is_finite() {
            return Err(INVALID);
        }
        let mut this = Self {
            api: Api::load()?,
            ctx: null_mut(),
            module: null_mut(),
            base: 0,
            bytes,
        };
        let api = &this.api;
        let (mut count, mut dev, mut uuid) = (0, 0, [0u8; 16]);
        unsafe {
            check((api.cuInit)(0))?;
            check((api.cuDeviceGetCount)(&mut count))?;
            if count != 1 {
                return Err((-2, 0));
            }
            check((api.cuDeviceGet)(&mut dev, 0))?;
            check((api.cuDeviceGetUuid_v2)(&mut uuid, dev))?;
            if &uuid != expected {
                return Err((-2, 0));
            }
            if elapsed(start) >= budget {
                return Err(TIMEOUT);
            }
            check((api.cuCtxCreate_v2)(&mut this.ctx, 4, dev))?; // CU_CTX_SCHED_BLOCKING_SYNC
            let (mut free, mut total) = (0, 0);
            check((api.cuMemGetInfo_v2)(&mut free, &mut total))?;
            if free < bytes + (2usize << 30) {
                return Err((-3, 0));
            }
            check((api.cuModuleLoadData)(&mut this.module, image))?;
            check((api.cuMemAlloc_v2)(&mut this.base, bytes))?;
        }
        Ok(this)
    }
    pub fn address(&self, offset: Address) -> Address {
        self.base + offset
    }
    fn range(&self, offset: Address, len: usize) -> Status<Address> {
        if offset > self.bytes.saturating_sub(len) as u64 || len > self.bytes {
            return Err(INVALID);
        }
        Ok(self.address(offset))
    }
    pub fn function(&self, name: &CStr) -> Status<Handle> {
        let mut f = null_mut();
        check(unsafe { (self.api.cuModuleGetFunction)(&mut f, self.module, name.as_ptr()) })?;
        Ok(f)
    }
    pub fn zero(&self, offset: Address, len: usize) -> Status<()> {
        check(unsafe { (self.api.cuMemsetD8_v2)(self.range(offset, len)?, 0, len) })
    }
    // Host types must have a plain, fully initialized repr(C) or array layout.
    pub unsafe fn upload<T>(&self, offset: Address, data: &[T]) -> Status<()> {
        let len = size_of_val(data);
        check(unsafe {
            (self.api.cuMemcpyHtoD_v2)(self.range(offset, len)?, data.as_ptr().cast(), len)
        })
    }
    pub unsafe fn read<T>(&self, offset: Address, out: &mut [T]) -> Status<()> {
        let len = size_of_val(out);
        check(unsafe {
            (self.api.cuMemcpyDtoH_v2)(out.as_mut_ptr().cast(), self.range(offset, len)?, len)
        })
    }
    pub fn sync(&self) -> Status<()> {
        check(unsafe { (self.api.cuCtxSynchronize)() })
    }
    // args must match the selected kernel signature; CUDA copies the values synchronously.
    pub unsafe fn launch(
        &self,
        kernel: Handle,
        x: u32,
        y: u32,
        block: u32,
        args: &mut [Handle],
    ) -> Status<()> {
        check(unsafe {
            (self.api.cuLaunchKernel)(
                kernel,
                x,
                y,
                1,
                block,
                1,
                1,
                0,
                null_mut(),
                args.as_mut_ptr(),
                null_mut(),
            )
        })
    }
}

#[cfg(test)]
mod driver_tests {
    use super::*;
    #[test]
    fn aligned_arena_and_overflow() {
        let mut a = Arena::default();
        assert_eq!(a.reserve::<[u8; 44]>(1), Ok(0));
        assert_eq!(a.reserve::<u32>(128), Ok(256));
        assert_eq!(a.bytes, 768);
        assert_eq!(a.reserve::<u64>(usize::MAX), Err(INVALID));
        assert_eq!(a.bytes, 768);
    }
}
