import run_final as F
import tl_run as R
f=R.load_features()
for name in ["L_ORB60_REF","L_ORB30_ATR","L_ORB60_TRAIL","S_ORB15","COMBO","L_ORB60_ON"]:
    print("\n"+"="*80); print("###",name); print("="*80)
    F.full_eval(name,f)
