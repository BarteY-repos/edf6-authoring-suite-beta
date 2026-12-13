#!/usr/bin/env python3
"""Frozen source-owned one-material FieldRender profile used by R2H.

The LUT below is *not* copied from EDF6. It is the exact deterministic table
produced by the earlier source-only writer and present in the user-confirmed
R2H runtime PASS. The historical tiny generator was not retained, so the
project-owned output is frozen as a compatibility constant until that generator
is recovered. Native universal LUT bytes are intentionally not embedded.
"""
from __future__ import annotations
import base64,hashlib,struct
from field_paint import ProjectedOrientation,ProjectedMaterial,pack_material_orientation_section

SOURCE_LUT_SHA256="083ff163bf8d7607b12df49f115275d8d08d18d0216d98d53b350da646a780cc"
SOURCE_MATERIAL_ORIENTATION_SHA256="d64a8c550c18069b54f708ae7a991f14ce8980f71be638e5da8b4301735b7b2d"
SOURCE_AUX_SHA256="7b742c398b1a841a160d67298c4e11857acc1db71c3f90509722ca74733cb814"

_SOURCE_LUT_B85=(
'Hj}PE1Y@5*uTOhF+0!*YH4uD1dV`xj8&$tPLiAQYWh#?EjL=Lz;`F^foL&h(tp1}veD_#CIGNZ!g#fTVOrwZEXgr!eC()cf49k^1'
'dY%kG=(JNm5<p!)rz)5}w1AL4Y!5v@;5FMmX;@A_RLh4zw}e_hOlH+Sx-'
'q;yCinzENR4<u6(jUMwGTNy1IYY8&XVgsKr7NdC;=coCey1x|CzWwRVz?GGED?OI!iJ@w>e)w`@caxEh0!i0Jd>I1E(NA4%5UwA+'
'%&a_9j3-i%um!3ONx!w?O7TUksE$LmjO?uNzH2sDiaU<Ylfvom$;Jmck@Gcni5c-Ghlf8v-'
'6b!<tz?rNcHpD>}(PKs6CRIUF}XFm^jXi!^*d506nkW>B&|lu$B0!kr#J^^YPyw(R9T9^ec=T(q%2^^#&e`$=g(2(?{58WJi%sig'
')#`HQkX1W2$x8vRp141K6RrVx5RRSttbAU$zEV#-'
'QC5|aWyTo9x_YsRNQkO~$*Z?;oD8gz+0?|6tnWFlKX0B+AbXyV>Iz<aPj=!KF#;;ThJRwE=orPazl8zl@rAFcpDwiu2+1N@~xPkN'
'_5?|VZ(HT<|f$+3Sx=O__70gNX<#qR+>BA#PFbkR3I^kQE>F{EKXCga3Fb2!pI6!2a@VtHRb%@{F2TfeV9Cy*gOk$@*Z#8+fLgRB'
')l?g|(`mV3iJUgQEmxdfv=vLuT>bq2UT!5<DlwTt{csY}E?tl>gG18*fjq;U&BT`pWch-I5T-'
'?2eJ^WIWEUtcgk=;R<j&$ACed6Y*!Ju22c2-'
'Q<Q%TIwoPmMr6tjH}tP{m|Fi?p&pR7DX#u`OvovoQre0Hm`%P^0xeE`fbN=v)>*ses5paOrYBTO*1+Rvmvo12dRFVyXc?x&#?M!p'
'TlP2lf>|!?Y4Vh^R(C7;p7Hr;v$2{$FlCNDTl#$H!(rtaD;O_zDR>LQvN}7Rf<BVgI&2gB3qNl?@_4(h6Ze*@1pQEQZ`ZY`GObIJ'
'HJTic+OO^_eI?@&y|{ERYgEsXL88w&z|yZ~Z_&5^4)S=l6O*)0UY&2J<IB&D_L3)f81f-'
'd`?15L{P3I(mFR?@tv#8r|4F;jC>x5wt`<IKiGk$9L~OOHT4Wb{w@nwlxeuB$7x!3|$02cRFQ1SSL9^<u(vMp8icfTn=PEX=+hE$'
'3*))iUBY`T9{}*Rh5817RGfyar#|8T2-JtETeTlW7l;)a7mFpOQRe=@%@KD<qNPrx-bhro?=ixuJ(sO1XU0|$be8k6>MEU_G(^0P'
'}8+OEq?GmY)V}}P8qL1O-l7Xyc%^sz)5I70qBiDJ|uKM$>BslUe|d)56odexRz}_mQOc7^lWKAiq$bciOZfo&`oYXsn>@-'
'h5&a!zGVYH{F)U%p4d}A67yU@Jp)=jp4hKGXnJ-'
'(7(c5(7$MX=V7Vba+e{8V)lJwwavLi@#0vX9vkgi=%P46;gUmcV9*)F5c)LqKDEpv5<@IzuAJTq45{#!ld#H*)L+1iN^PXQnX3iZ'
'yZp9}+Gcde95iS}(eWgo25lC}Dk}oko25nzGTsS*FMzOI#`F0RKpmQ-l&G&#lK5Lag&sjM>{Q+S=3xu#fz6{AgF7-'
't}2Uz1hlx~eatV@?bs-9&(nk-vCKqMkR;My`jV@v}-'
'IFPA6urL=sB(DNMZ|PV+5VT=GWAYY17bOxvW$M*Fa5;uP@(waT8|aciyY=!uLauH;^6e=<6wDt$q<<Jb1mR^qe7QJ32Lz=*mXP#5'
'1hpwXk>!~_?LK}$p4B}*rN8JrMgyomI#dWi!V*tDdLlPIAE66B)G4w+DW$MI+0dXqE|3mCV5zG>{lyGECeO$|%5MWcatEzIU@p@='
'$BivMR`V)7wYYFV6%E8b=X3--'
'5}{{53J+&L4)8-iO&c0N>C$pPRr>`%HWIcy;_pU3lF+t34+>2{r;^`3JAKtY%8Nult<$MMuGpwOR-oZN&AMhkp!=afQ6n`!RVPwE'
'sXQ}3qAb`y7?dqPNTDP@@N^13h!=@KaxtAgl_NbrGz&dHEfzmOd-'
'=^il^<q5YcGI4h;3Ov>I@h^E~0oplI}7;8y7x6JYq0EO)o4zX^tm9K{}W~+Lm!W-;jJiUu8r;d9;;4qaKw$dD&b(-'
'vR?aR{8lqq16#TubD?a)E?A5B5s;Mcc(i)|1JYR^?N}-'
'4i`W_<9Sm)ER{t)Gb02(6^#}^U&<0c;%09?=ynr63jVM^kz_4CRjRH&amrjjGvc^FV)`IIFgRF0QVfSa$(X@FSF^u9O_Py6o==iJ'
'Q?9x|zFez5PJbglG4|;`e*Ee`Bv5}p(;d}4Z4O^PC!%yfC8hB`g%nRe(Jxd!qivWzX;jxfji3TPc3_S^YQC{RCQl7N?p+%{b?kjU'
'L4=J!QG5bFtb0#9_Wo%;#L&k;^Lj=<rlli35L_ldXI~{hJ)Pw}w^qVFIGJ}pLLrktryqGg5_=>+{sI#}@W>@U;3zXb@n{4;fXQk<'
'K`^#JMsVOhWMjrXb3_q89JaSWth-V_Ga)!X1yo)?{cLwY2nyyt4*2>${u4buS-KlPrBT8@3*-'
'<#?3C9&OP8NOrJfK!!rccxMLt14K{@n3YuPhDM;~E7@2+7#rK*WQylg-}Hn}f8GoLp-2m5?LjUH-'
'0*l<}thjXYto^zl;Yb$p@YECje1DAO|fEkrOGwr=T(Htf|4e;qc_VAKG#YPrC-'
'5!5GlY)0XIjkQ*JF<H|(2X5GA#><H?Mmf7R!99lU)5ee%@!O#diAC}mrc_?6yaGuZGe(KLpQWP8hac+9RyWBwXwE74nm<oICU^T$'
'U$;HDW4)g<Ose%bG(;6@Rx5sV(eW$MBk7=04;AnQr&JpFUBQ5g#V8~64x_75Db1kTZ}9}@+V0^f|wmYztmDcATpCa#f@@6=p<}E6'
'KWejp#)<;v#qQ^!ZbQR2r)@M)u&ND%Ykh`iX_!OJQ*rJ1By;RNi1GKNW&06p;j3`-}ulz?8Bu%$-'
'weHp_p4gNfTl}j3g>QZ%rjXm$nW+u5Zdds>^{ui0OVmPxq}oQEVzd11_LId*PiuOWJKe3}vG|`ru_gRB;kNoh)fRP~8VVu0ZKN)w'
'B;knHqjRIzDJWs=+@%xN9puenV|PX(PxzBzLAir!N>kCZhK}b4FG^b%t?3b-'
'@lk1hZ&Awe+JsArMqRyfG?2@m29Xzxr1{co8u`B0_dQ+oqR3L*uDF_ok~rwpR2$>g+^6yw)5)_WBP%K^CYz;v@w>pqI%#<R6?qLw'
'd<RGDllKOEFD9+k>7!udfe2o(T><6v#?Hte`?ZOH(mFdp6NN??);>nY4vJ<TKAbKiNM&_*rv5HiRHPxqsX~_^IJOjC6TFfj4qMHU'
'<_ydSn+rzB>><bVrXs8~2?)ML9e_T{}WMTd!L{X@em@uBK%_cLUBoc$8T{x0N<Ovo1wG9)MCmTH_}`p3-qX)F2-'
'}W|d+;A8epN=~4qfMc_X_ZlzH_Z2S2>kDC}iMXYo^)a7_T%Ha_}v#OFlq&;IlI>m}U1QbR<md&F+!fqcwF9$<EhfK;pQ|1;w9yCZ'
'ljJPB}Hu!`<u3mUQ(%0ucUfOs+AZqYG=G1OK`!Fd#H-'
'&6Jxq7ca1C|9p!T1P2iE61nq&a#&(SlSz`TZY1tpzwg9^#%rZGehCo*OSew$YP5Z>v~9R*bejgL73sMhJF4n7wg87rbjfdWXn9L_'
'jz^zRMLp#rK&$_t#23R|#D`HjU~(8y09knMo);K@U$qIsr&O+K9J4E}s`aJm_&hX_hrW5zogyx)Vk}XteM<c(;^5%oK4x_TwKvaO'
'5ICzhg*01wku6*^gpBp>FLxHav?!XEvNZNlp+yS%^eG8h$507ld;^=cWojJEQkLs7ic57Ca?Brz#siv1%nh(oV5JVn?Dr$_WcU_B'
'UETXN;9V;le9FBr)tfLNjSU+su+cc<VVomP;`|eOP)wPpZj3ZsBJ??NKs6Hkt)LZ*<T<8>bXMa!)-'
'z+yhfSnMe{q9#23&9{1=yxGV}k4I#ZiJO6<``wEXez9DBn989%9WBb27`h}-'
'H4n2rISSu$$4yHXmy9XFQXYHdsy`4)xGpfQqTZolDGbTenI~}}0#2*DdK}2jninAL(Xwh^)<Y$pQu?2EJs^qOcTlI)Q7N#ga;!%e'
'_fMFUx7wM=#`nS$LQIUE-rTU0I!_wV8jT*E*^5;W8K&UN0ChxyMKH||nR2oV@xP<IH%dU+;w0iJ9j+dW4A{1UfZkvxkM7@DNej*w'
'_WL8l>$|8Y4qZt`LzO<x1DU&Zh{(K`qH{ho}XGStUR?liaL0-'
'o|y8;hB5TYzUKpj*+M^FtuclSX*HHRNRbJYbuv_GsrA?Rm6x<p_<VFx=uuFy3=+`)=IU@=8Mt6Bj+Gmis6CM9-'
'12<u`$Ps?jR@4{X`mRWp1?rcXt2THm<m}iqfSiRys;d-'
'Y&UkcMc(PO<pqwWzt;>c1z#l3+(_l)vC%tY=yRmj9XNU`ERHII8gkITb8#N0tYT+C!YD;lFf)x`)u+U0#e@F3PcHveHjo;XN9)@^'
'1#r=N{I^>hzF$k=Z_zGe(R+i7?|wF-DYYhwvNxkt7<DJ+RTwJ`iXNDZAnFrzL%!8VLOVfP6?HB19PU`kd$kHb_y!ylzU;@KcRk!b'
'8bVOB;z$T}22Gt%KcHjC>%bd5<q%V{D%bg#)gqM8jqsL~HV<*1H86Q6oNhQIti&DAJBZS%cAIPiNv0m=qGNY4;H+8la7*eJq2hv?'
')zfz2R4c5xm+RTKX{D-;PoCYu{RSUV>`aDr_<_Vai@nk-'
'vCF<A9K%E7xn-W$|C`jC!259U)o%albw4@5;jY4^)MPe!0WFvDd(37*wHvf$x8OT~pi-BEr&VrQa0$GPu3KG{V;X2MWENg!%Jc1J'
'}&92Rjub)Q~8;l_AB4<&m)y5GY<1DHxbA<t$%oGsEmu(Sw3WFJO9K*V`JxiJ7gOS@k{&j9W|<>Hn;mJ}#Iy21}Y?VN``6C!9oF4_'
'}65|EWZLSNTCjiD|+nV6V7YH0gEle{56+gLk4g8p1Teh*eaSAxksGfrVY0>Cvts2RgR=En^`e|JSc0(M(J<I;&hAmqnBnN4j!wb;'
'@=s4r(g*)9-1Q^VUmGs6EqG_<2X#j{aA(nJ71Y#mfTz|yZkwmkzrdd#anWl-'
'8am*lrVv`BP6#3eyKT&ngySye(m<1$}AVU{^QGDqM(S68J!fqGFtQY(Hxbe5|-'
'n7%GP1@d!0Fs%<h=u0g>@=Cry@*~|oC7?k+3D8tO'
)

def sha256_bytes(b:bytes)->str:
    return hashlib.sha256(b).hexdigest()

def build_source_lut()->bytes:
    b=base64.b85decode(_SOURCE_LUT_B85.encode('ascii'))
    if len(b)!=4096 or sha256_bytes(b)!=SOURCE_LUT_SHA256:
        raise AssertionError('source-owned FieldRender LUT fixed point drift')
    return b

def build_material_orientation(*, projection_scale_detail:float=5.0, projection_scale_base:float=20.0)->bytes:
    """One material + two orientation records, exact R2H semantic profile.

    Implemented through the public semantic Field Terrain primitives so the
    historical runtime-positive fixed point is also the regression oracle for
    generalized material/orientation authoring.
    """
    orientations=(
        ProjectedOrientation((90.0,0.0,0.0),(float(projection_scale_detail),)*3,(0.0,0.0)),
        ProjectedOrientation((90.0,0.0,0.0),(float(projection_scale_base),)*3,(0.0,0.0)),
    )
    material=ProjectedMaterial(0,((0,1),),(0,),(1,),(0,),6.0,(1.0,1.0,1.0))
    out=pack_material_orientation_section((material,),orientations)
    if projection_scale_detail==5.0 and projection_scale_base==20.0 and sha256_bytes(out)!=SOURCE_MATERIAL_ORIENTATION_SHA256:
        raise AssertionError('material/orientation fixed point drift')
    return out

def build_aux()->bytes:
    b=bytes.fromhex('0000000008000000')
    if sha256_bytes(b)!=SOURCE_AUX_SHA256: raise AssertionError('aux fixed point drift')
    return b
