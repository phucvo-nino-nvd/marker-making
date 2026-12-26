            // Private Energy::operator() only. Each Near owns a band that
            // is immutable until rebuild() destroys the entry.
            const V scaled=d*(1./factor);
            V correction;
            bool hit;
#ifdef IU_E4_MEMO
            if (k.known && std::memcmp(&k.delta,&d,sizeof(V))==0) {
                hit=k.hit;
                correction=k.correction;
            } else
#endif
            {
                Projection proj;
#ifdef IU_E4_FLOOR
                hit=proj.inside<true>(k.band,scaled);
#else
                hit=proj.inside(k.band,scaled);
#endif
                correction=proj.d;
#ifdef IU_E4_MEMO
                k.known=true;
                k.delta=d;
                k.hit=hit;
                k.correction=correction;
#endif
            }
#ifdef IU_E4_PROOF
            // Also check intermediate results that need not affect final
            // poses. Use a clean, uncached original Projection each time.
            Projection original;
            if (hit!=original.inside(k.band,scaled) ||
                (hit && std::memcmp(&correction,&original.d,sizeof(V))!=0))
                throw std::logic_error("Energy projection mismatch");
#endif
            if (hit) {
                V diff=correction*factor;
