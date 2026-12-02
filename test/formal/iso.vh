// iso.sby, in ts_sm's scope (each copy in iso.sv): the resources dealt once (SHARE constant, the
// dealing iso.sby's task gives) and the PIN_MASKs disjoint, whatever the host writes. (That each SM
// writes only pins in its own PIN_MASK is sm_pins.sby's.)
always @(*) begin
    assume (g_c[0].share_r == `ISO_SH0 && g_c[1].share_r == `ISO_SH1);
    assume ((g_c[0].pin_mask_r & g_c[1].pin_mask_r) == 16'd0);
end
