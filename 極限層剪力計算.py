import pandas as pd
import numpy as np
import re # ‼️ V6: 需要 re 模組

# --- 
# ‼️‼️‼️ 使用者設定 ‼️‼️‼️
# ---
# 
# ‼️ 1. 載重組合
USER_LOAD_COMBO = "SPECYF"
#
# ‼️ 2. 選擇要計算的方向: 'X' 或 'Y'
DIRECTION_TO_CALCULATE = 'Y'
#
# -----------------------------------

# --- 檔案名稱 (自動匹配) ---
COLUMN_CSV_FILE = f"ETABS_Column_Data_{USER_LOAD_COMBO}.csv"
GIRDER_CSV_FILE = f"ETABS_Girder_Data_{USER_LOAD_COMBO}.csv"
OUTPUT_CSV_FILE = f"ETABS_Column_Vp_Calc_{DIRECTION_TO_CALCULATE}_{USER_LOAD_COMBO}.csv"
# ---------------------

# 
# ‼️‼️‼️ V6: 複製 V11/V12 的 Mp/H 計算函式 ‼️‼️‼️
# 
MATERIAL_FY_MAP = {"SN490": 3.3, "SM570": 4.28}
section_properties_cache = {}

def parse_beam_section(section_name):
    """
    (V12 函式)
    解析 (BH/RH) 斷面名稱，計算 Mp (tf-m) 和 H (m)。
    """
    if section_name in section_properties_cache: 
        return section_properties_cache[section_name]
    
    match = re.match(r'(BH|RH)(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)([A-Z0-9]+)', section_name, re.IGNORECASE)
    
    if not match:
        section_properties_cache[section_name] = {"Mp": 0, "H": 0}
        return section_properties_cache[section_name]
    
    try:
        # 斷面名稱中的尺寸通常為 mm
        H_mm = float(match.group(2))
        B_mm = float(match.group(3))
        tw_mm = float(match.group(4))
        tf_mm = float(match.group(5))
        
        # 轉換為 cm 進行 Mp 計算
        H_cm, B_cm, t_web_cm, t_flange_cm = H_mm / 10, B_mm / 10, tw_mm / 10, tf_mm / 10
        material = match.group(6).upper()
        
        Fy = MATERIAL_FY_MAP.get(material, 0)
        if Fy == 0: 
            for key in MATERIAL_FY_MAP:
                if material.startswith(key):
                    Fy = MATERIAL_FY_MAP[key]
                    break
            if Fy == 0:
                raise ValueError(f"未知的梁鋼材: {material}")

        # Zp (cm^3)
        Zp = ((B_cm * t_flange_cm) * (H_cm / 2 - t_flange_cm / 2) + (H_cm - 2 * t_flange_cm) / 2 * t_web_cm * (H_cm - 2 * t_flange_cm) / 4) * 2
        
        # Mp (tf-m)
        Mp = Zp * Fy / 100 
        
        # ‼️ V6: 儲存梁深 H (單位: m)
        H_m = H_mm / 1000.0 
        
        section_properties_cache[section_name] = {"Mp": Mp, "H": H_m}
        return section_properties_cache[section_name]
    
    except (ValueError, IndexError) as e:
        print(f"警告：解析梁斷面 '{section_name}' 失敗: {e}")
        section_properties_cache[section_name] = {"Mp": 0, "H": 0}; return section_properties_cache[section_name]
# -----------------------------------------------------------


def load_data(col_file, girder_file):
    """載入兩個 CSV 檔案"""
    print("... 正在載入 CSV 檔案 ...")
    try:
        df_cols = pd.read_csv(col_file)
        print(f"✅ 成功載入 {col_file} ({len(df_cols)} 筆柱資料)")
    except FileNotFoundError:
        print(f"❌ 錯誤：找不到檔案 {col_file}")
        return None, None
        
    try:
        df_girders = pd.read_csv(girder_file)
        print(f"✅ 成功載入 {girder_file} ({len(df_girders)} 筆大梁資料)")
    except FileNotFoundError:
        print(f"❌ 錯誤：找不到檔案 {girder_file}")
        return None, None
        
    return df_cols, df_girders

def calculate_joint_ratios_and_depths(df_girders, combo_name, direction):
    """
    (Vp 邏輯 步驟 2 - V6 修正版)
    計算:
    1. Sum(Mp) / Sum(Mbe) 比值 (依方向)
    2. 每個節點的最大梁深 MaxDepth
    """
    print(f"... 正在計算所有梁節點的比值 (僅 {direction} 向) 和最大梁深 ...")
    
    mbe_start_col = f"M3_start (ton-m) @ {combo_name}"
    mbe_end_col = f"M3_end (ton-m) @ {combo_name}"
    
    if mbe_start_col not in df_girders.columns or 'Mp (tf-m)' not in df_girders.columns:
        print(f"❌ 錯誤：大梁 CSV 中缺少 '{mbe_start_col}' 或 'Mp (tf-m)' 欄位。")
        return None

    # 
    # ‼️‼️‼️ V6 步驟 A: 計算梁深 H ‼️‼️‼️
    # 
    # (我們使用 V11 腳本中計算的 Mp，但我們需要重新計算 H)
    if '梁斷面' not in df_girders.columns:
        print(f"❌ 錯誤：大梁 CSV '{GIRDER_CSV_FILE}' 中缺少 '梁斷面' 欄位。")
        return None
        
    # .apply() 會對 '梁斷面' 欄中的每個值呼叫 parse_beam_section
    # 並從回傳的字典中提取 'H'
    df_girders['H (m)'] = df_girders['梁斷面'].apply(lambda x: parse_beam_section(x)['H'])
    
    # --------------------------------------------------

    # 
    # ‼️‼️‼️ V6 步驟 B: 篩選方向 ‼️‼️‼️
    # 
    if '走向' not in df_girders.columns:
        print(f"❌ 錯誤：大梁 CSV '{GIRDER_CSV_FILE}' 中缺少 '走向' 欄位。")
        return None

    if direction.upper() == 'X':
        df_girders_filtered = df_girders[df_girders['走向'].str.startswith('X', na=False)].copy()
    elif direction.upper() == 'Y':
        df_girders_filtered = df_girders[df_girders['走向'].str.startswith('Y', na=False)].copy()
    else:
        print(f"❌ 錯誤：未知的方向 '{direction}'。")
        return None
        
    print(f"   ... 從 {len(df_girders)} 根大梁中，篩選出 {len(df_girders_filtered)} 根 {direction} 向的梁。")

    # --------------------------------------------------
        
    # --- 建立「方向性」節點資料庫 (用於 Ratio) ---
    if df_girders_filtered.empty:
        print(f"   [警告] 找不到任何 {direction} 向的梁，所有 Ratio 將設為 1.0。")
        # 建立一個空的 df，以便後續合併
        df_joints_sum = pd.DataFrame(columns=['SumMp', 'Mbe_abs', 'Ratio'])
    else:
        df_i = df_girders_filtered[['端點 i (Joint)', 'Mp (tf-m)', mbe_start_col]]
        df_i = df_i.rename(columns={'端點 i (Joint)': 'Joint', mbe_start_col: 'Mbe'})

        df_j = df_girders_filtered[['端點 j (Joint)', 'Mp (tf-m)', mbe_end_col]]
        df_j = df_j.rename(columns={'端點 j (Joint)': 'Joint', mbe_end_col: 'Mbe'})
        
        df_joints = pd.concat([df_i, df_j])
        df_joints.fillna(0, inplace=True)
        df_joints['Mbe_abs'] = df_joints['Mbe'].abs()
        
        df_joints['Joint'] = df_joints['Joint'].astype(str)
        df_joints = df_joints.rename(columns={'Mp (tf-m)': 'SumMp'})
        df_joints_sum = df_joints.groupby('Joint')[['SumMp', 'Mbe_abs']].sum()
        
        # V4 邏輯: Ratio = Sum(Mp) / Sum(Mbe)
        df_joints_sum['Ratio'] = df_joints_sum['SumMp'] / df_joints_sum['Mbe_abs']
        df_joints_sum['Ratio'] = df_joints_sum['Ratio'].replace([np.inf, -np.inf], 1.0)
        df_joints_sum['Ratio'] = df_joints_sum['Ratio'].fillna(1.0)
    
    print(f"   ... 成功計算 {len(df_joints_sum)} 個 {direction} 向節點的比值。")

    # 
    # ‼️‼️‼️ V6 步驟 C: 建立「最大梁深」資料庫 (使用所有方向的梁) ‼️‼️‼️
    # 
    # (梁深 H 與方向無關，我們需要所有連接到節點的梁)
    df_i_depth = df_girders[['端點 i (Joint)', 'H (m)']].rename(columns={'端點 i (Joint)': 'Joint'})
    df_j_depth = df_girders[['端點 j (Joint)', 'H (m)']].rename(columns={'端點 j (Joint)': 'Joint'})
    
    df_depths = pd.concat([df_i_depth, df_j_depth])
    df_depths['Joint'] = df_depths['Joint'].astype(str)
    
    # ‼️ 關鍵: 取得每個節點的最大 (max) 梁深
    df_joint_max_depth = df_depths.groupby('Joint')['H (m)'].max()
    df_joint_max_depth = df_joint_max_depth.rename('MaxDepth (m)')
    
    print(f"   ... 成功計算 {len(df_joint_max_depth)} 個節點的最大梁深。")
    
    # ‼️ V6 修正: 合併 Ratio 和 MaxDepth
    df_joint_final = pd.merge(df_joints_sum, df_joint_max_depth, left_index=True, right_index=True, how='outer')
    
    # (fillna 1.0 是針對 Ratio，fillna 0.0 是針對 MaxDepth)
    df_joint_final['Ratio'] = df_joint_final['Ratio'].fillna(1.0)
    df_joint_final = df_joint_final.fillna(0) # 替換剩餘的 NaN (SumMp, Mbe_abs, MaxDepth)
    
    return df_joint_final


def calculate_column_vp(df_cols, df_joint_data, combo_name, direction):
    """
    (Vp 邏輯 步驟 1, 3, 4 - V6 修正版)
    計算每根柱的 Vp，並加總到樓層。
    """
    print(f"... 正在計算每根柱的 Vp (方向: {direction}) ...")
    
    # 1. 根據方向選擇 Mce 欄位
    if direction.upper() == 'X':
        print("   (使用柱 M3 作為 Mce)")
        mce_bot_col = f"M3_start (ton-m) @ {combo_name}"
        mce_top_col = f"M3_end (ton-m) @ {combo_name}"
    elif direction.upper() == 'Y':
        print("   (使用柱 M2 作為 Mce)")
        mce_bot_col = f"M2_start (ton-m) @ {combo_name}"
        mce_top_col = f"M2_end (ton-m) @ {combo_name}"
    else:
        print(f"❌ 錯誤：未知的方向 '{direction}'。請設為 'X' 或 'Y'。")
        return None
        
    joint_bot_col = '端點 i (Joint)'
    joint_top_col = '端點 j (Joint)'
    
    if mce_bot_col not in df_cols.columns or mce_top_col not in df_cols.columns:
        print(f"❌ 錯誤：柱 CSV 中缺少 '{mce_bot_col}' 或 '{mce_top_col}' 欄位。")
        return None
        
    # 2. 將柱端點 ID 轉為 str，以匹配 Ratio 表的索引
    df_cols[joint_bot_col] = df_cols[joint_bot_col].astype(str)
    df_cols[joint_top_col] = df_cols[joint_top_col].astype(str)
    
    # 3. ‼️ V6 修正: 合併整個 df_joint_data
    
    # 合併柱底 (i-end)
    # (我們只需要 Ratio_bot, SumMp_bot, SumMbe_bot)
    df_cols = df_cols.merge(df_joint_data, left_on=joint_bot_col, right_index=True, how='left')
    df_cols = df_cols.rename(columns={
        'Ratio': 'Ratio_bot', 'SumMp': 'SumMp_bot', 'Mbe_abs': 'SumMbe_bot', 
        'MaxDepth (m)': 'MaxDepth_bot' # (雖然用不到，但先合併)
    })
    
    # 合併柱頂 (j-end)
    df_cols = df_cols.merge(df_joint_data, left_on=joint_top_col, right_index=True, how='left')
    df_cols = df_cols.rename(columns={
        'Ratio': 'Ratio_top', 'SumMp': 'SumMp_top', 'Mbe_abs': 'SumMbe_top',
        'MaxDepth (m)': 'MaxDepth_top' # (‼️ V6: 這是我們需要的)
    })
    
    # 4. 處理懸臂柱 (Ratio = NaN)
    df_cols['Ratio_bot'] = df_cols['Ratio_bot'].fillna(1.0)
    df_cols['Ratio_top'] = df_cols['Ratio_top'].fillna(1.0)
    # 處理查核欄位的 NaN (設為 0)
    df_cols = df_cols.fillna({
        'SumMp_bot': 0, 'SumMbe_bot': 0,
        'SumMp_top': 0, 'SumMbe_top': 0,
        'MaxDepth_bot': 0, 'MaxDepth_top': 0 # ‼️ V6: 處理梁深的 NaN
    })

    # 
    # ‼️‼️‼️ V6: 步驟 5 (計算 Ln) ‼️‼️‼️
    # 
    df_cols['Ln (m)'] = df_cols['柱長 (m)'] - df_cols['MaxDepth_top']
    # 確保 Ln > 0 (避免除零錯誤)
    df_cols.loc[df_cols['Ln (m)'] <= 0, 'Ln (m)'] = df_cols['柱長 (m)']
    
    # 5. 步驟 6: 計算 Mcp (柱塑性彎矩)
    df_cols['Mce_bot_abs'] = df_cols[mce_bot_col].abs()
    df_cols['Mce_top_abs'] = df_cols[mce_top_col].abs()
    
    df_cols['Mcp_bot'] = df_cols['Mce_bot_abs'] * df_cols['Ratio_bot']
    df_cols['Mcp_top'] = df_cols['Mce_top_abs'] * df_cols['Ratio_top']
    
    # 6. 步驟 7: 計算單支柱的 Vp
    # ‼️ V6 修正: 使用 Ln (m)
    df_cols['Vp (ton-f)'] = (df_cols['Mcp_bot'] + df_cols['Mcp_top']) / df_cols['Ln (m)']
    
    df_cols['Vp (ton-f)'] = df_cols['Vp (ton-f)'].replace([np.inf, -np.inf], 0).fillna(0)
    
    print("   ... 成功計算所有柱的 Vp。")
    return df_cols

# 
# ‼️ V3 新增函式 (V6 修正標題)
# 
def print_verification_example(df_cols_vp, combo_name, direction):
    """
    (Vp 邏輯 步驟 5)
    從已完成計算的 df_cols_vp 中挑選第一筆資料，
    並詳細印出其計算過程。
    """
    
    print("\n" + "="*40)
    print(f" 計算查核範例 (取第一筆柱資料)")
    print("="*40)
    
    if df_cols_vp.empty:
        print("   (無資料可供查核)")
        return
        
    # 1. 取得範例柱 (第一筆)
    try:
        example_col = df_cols_vp.iloc[0]
    except IndexError:
        print("   (無資料可供查核)")
        return

    # 2. 找出 Mce 欄位名稱
    if direction.upper() == 'X':
        mce_bot_col = f"M3_start (ton-m) @ {combo_name}"
        mce_top_col = f"M3_end (ton-m) @ {combo_name}"
    else:
        mce_bot_col = f"M2_start (ton-m) @ {combo_name}"
        mce_top_col = f"M2_end (ton-m) @ {combo_name}"

    # 3. 印出所有查核資訊
    print("--- [ 1. 柱基本資料 ] ---")
    print(f"  柱編號 (Name): {example_col['柱編號 (Name)']}")
    print(f"  樓層 (Story): {example_col['樓層']}")
    print(f"  柱總長 (L):    {example_col['柱長 (m)']:.3f} m")
    # ‼️ V6 新增
    print(f"  柱頂最大梁深 (d): {example_col['MaxDepth_top']:.3f} m")
    print(f"  柱淨高 (Ln = L-d): {example_col['Ln (m)']:.3f} m")

    # V5 修正: 更新公式標題
    print(f"\n--- [ 2. 節點比值 (Ratio = Sum|Mp| / Sum|Mbe|), 僅 {direction} 向梁 ] ---")
    print(f"  [柱底] 節點 ID: {example_col['端點 i (Joint)']}")
    print(f"  [柱底] Sum|Mp| (梁, {direction}-dir): {example_col['SumMp_bot']:.2f} tf-m")
    print(f"  [柱底] Sum|Mbe| (M3, {direction}-dir): {example_col['SumMbe_bot']:.2f} tf-m")
    print(f"  [柱底] Ratio_bot:    {example_col['Ratio_bot']:.4f}")
    
    print(f"\n  [柱頂] 節點 ID: {example_col['端點 j (Joint)']}")
    print(f"  [柱頂] Sum|Mp| (梁, {direction}-dir): {example_col['SumMp_top']:.2f} tf-m")
    print(f"  [柱頂] Sum|Mbe| (M3, {direction}-dir): {example_col['SumMbe_top']:.2f} tf-m")
    print(f"  [柱頂] Ratio_top:    {example_col['Ratio_top']:.4f}")

    print("\n--- [ 3. 柱端塑性彎矩 (Mcp = |Mce| * Ratio) ] ---")
    print(f"  Mce_bot (原始 {direction}-dir 彎矩): {example_col[mce_bot_col]:.2f} tf-m")
    print(f"  Mcp_bot = |{example_col[mce_bot_col]:.2f}| * {example_col['Ratio_bot']:.4f} = {example_col['Mcp_bot']:.2f} tf-m")
    
    print(f"\n  Mce_top (原始 {direction}-dir 彎矩): {example_col[mce_top_col]:.2f} tf-m")
    print(f"  Mcp_top = |{example_col[mce_top_col]:.2f}| * {example_col['Ratio_top']:.4f} = {example_col['Mcp_top']:.2f} tf-m")

    # ‼️ V6 修正: 使用 Ln
    print("\n--- [ 4. 柱 Vp 計算 (Vp = (Mcp_bot + Mcp_top) / Ln) ] ---")
    print(f"  Vp = ({example_col['Mcp_bot']:.2f} + {example_col['Mcp_top']:.2f}) / {example_col['Ln (m)']:.3f}")
    print(f"  Vp = {example_col['Vp (ton-f)']:.2f} tf")
    print("="*40)

# -----------------------------------------------------------

def main():
    """主執行函式"""
    
    # 步驟 1: 載入資料
    df_cols, df_girders = load_data(COLUMN_CSV_FILE, GIRDER_CSV_FILE)
    if df_cols is None:
        return

    # 步驟 2: 計算節點比值 (‼️ V6 修正: 呼叫新函式)
    df_joint_data_full = calculate_joint_ratios_and_depths(df_girders, USER_LOAD_COMBO, DIRECTION_TO_CALCULATE)
    if df_joint_data_full is None:
        return
        
    # 步驟 3: 計算柱 Vp
    df_cols_vp = calculate_column_vp(df_cols, df_joint_data_full, USER_LOAD_COMBO, DIRECTION_TO_CALCULATE)
    if df_cols_vp is None:
        return

    # 步驟 4 (印出查核範例)
    print_verification_example(df_cols_vp, USER_LOAD_COMBO, DIRECTION_TO_CALCULATE)

    # 步驟 5: 樓層加總
    print("\n... 正在依樓層加總 Vp ...")
    
    if '樓層' not in df_cols_vp.columns:
        print("❌ 錯誤：柱 CSV 中缺少 '樓層' 欄位。")
        return
        
    df_story_shear = df_cols_vp.groupby('樓層')['Vp (ton-f)'].sum().reset_index()
    
    # 排序
    try:
        df_story_shear['SortKey'] = df_story_shear['樓層'].str.upper()
        df_story_shear['SortKey'] = df_story_shear['SortKey'].replace(r'[R]', '999', regex=True)
        df_story_shear['SortKey'] = df_story_shear['SortKey'].str.extract(r'(\d+\.?\d*)').astype(float)
        df_story_shear = df_story_shear.sort_values(by='SortKey', ascending=False)
    except:
        df_story_shear = df_story_shear.sort_values(by='樓層', ascending=False)
        
    
    # --- 最終輸出 ---
    print("\n" + "="*40)
    print(f" 最終結果：極限層剪力 Vp (ton-f)")
    print(f" 載重組合: {USER_LOAD_COMBO}")
    print(f" 分析方向: {DIRECTION_TO_CALCULATE}")
    print("="*40)
    print(df_story_shear[['樓層', 'Vp (ton-f)']].to_string(index=False))
    print("="*40)
    
    # 儲存包含 Vp 計算過程的詳細 CSV
    try:
        # ‼️ V6 修正: 增加查核欄位到輸出
        final_columns = [
            '樓層', '柱編號 (Name)', '柱斷面', '柱長 (m)', 'MaxDepth_top', 'Ln (m)',
            '端點 i (Joint)', 'Mce_bot_abs', 'SumMbe_bot', 'SumMp_bot', 'Ratio_bot', 'Mcp_bot', 
            '端點 j (Joint)', 'Mce_top_abs', 'SumMbe_top', 'SumMp_top', 'Ratio_top', 'Mcp_top', 
            'Vp (ton-f)'
        ]
        # 篩選出實際存在的欄位
        final_columns = [col for col in final_columns if col in df_cols_vp.columns]
        
        df_cols_vp.to_csv(OUTPUT_CSV_FILE, index=False, encoding='utf-8-sig', columns=final_columns)
        print(f"\n✅ 詳細計算過程已儲存至 {OUTPUT_CSV_FILE}")
    except Exception as e:
        print(f"\n⚠️ 儲存詳細 CSV 失敗: {e}")


# --- 執行主程式 ---
if __name__ == "__main__":
    if not 'pd' in globals():
        print("❌ 錯誤：此腳本需要 'pandas' 和 'numpy' 函式庫。")
        print("   請執行 'pip install pandas numpy' 來安裝。")
    else:
        main()