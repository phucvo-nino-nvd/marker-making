#![allow(clippy::inline_always)]

mod circle;
mod edge;
mod error;
mod point;
mod rect;
mod rotation_cache;
mod simple_polygon;
mod vertex_avx;

#[doc(inline)]
pub use circle::Circle;
#[doc(inline)]
pub use edge::Edge;
#[doc(inline)]
pub use error::GeometryError;
#[doc(inline)]
pub use point::Point;
#[doc(inline)]
pub use rect::Rect;
#[doc(hidden)]
pub use rotation_cache::RotationCache;
#[doc(inline)]
pub use simple_polygon::SPolygon;
pub(crate) use simple_polygon::ray_crosses;
