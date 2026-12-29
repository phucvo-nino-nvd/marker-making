//! CPU geometry, search and batch repair. One library owns both opaque handle types.
//! Each Python worker owns its own tables and serializes access to those handles.
mod assign;
mod ffi;
mod guided;
mod improve;
mod place;
mod population;
mod profile;
mod relax;
mod rows;
