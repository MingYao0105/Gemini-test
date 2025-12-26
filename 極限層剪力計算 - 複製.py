import pandas as pd
import numpy as np

# --- 
# ‼️‼️‼️ 使用者設定 ‼️‼️‼️
# ---
# 
# ‼️ 1. 載重組合
USER_LOAD_COMBO = "SPECXF"
#
# ‼️ 2. 選擇要計算的方向: 'X' 或 'Y'
DIRECTION_TO_CALCULATE = 'X'
#
# -----------------------------------

# --- 檔案名稱 (自動匹配) ---
COLUMN_CSV_FILE = f"ETABS_Column_Data_{USER_LOAD_COMBO}.csv"
GIRDER_CSV_FILE = f"ETABS_Girder_Data_{USER_LOAD_COMBO}.csv"
OUTPUT_CSV_FILE = f"ETABS_Column_Vp_Calc_{DIRECTION_TO_CALCULATE}_{USER_LOAD_COMBO}.csv"
# ---------------------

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

def calculate_joint_ratios(df_girders, combo_name, direction):
    """
    (Vp 邏輯 步驟 2 - V5 修正版)
    計算模型中「每個節點」的 (Sum(Mp) / Sum(Mbe)) 比值。
    Mbe 永遠使用 M3。
    ‼️ V5 修正: 只計算 'direction' 方向的梁
    """
    print(f"... 正在計算所有梁節點的 Sum(Mp)/Sum(Mbe) 比值 (僅 {direction} 向) ...")
    
    mbe_start_col = f"M3_start (ton-m) @ {combo_name}"
    mbe_end_col = f"M3_end (ton-m) @ {combo_name}"
    
    if mbe_start_col not in df_girders.columns or 'Mp (tf-m)' not in df_girders.columns:
        print(f"❌ 錯誤：大梁 CSV 中缺少 '{mbe_start_col}' 或 'Mp (tf-m)' 欄位。")
        return None

    # 
    # ‼️‼️‼️ V5 邏輯修正: 根據方向篩選梁 ‼️‼️‼️
    # 
    if '走向' not in df_girders.columns:
        print(f"❌ 錯誤：大梁 CSV '{GIRDER_CSV_FILE}' 中缺少 '走向' 欄位。")
        print("   請執行 V12 或 V13 (包含走向) 版本的「擷取大梁資訊」腳本。")
        return None

    if direction.upper() == 'X':
        # 包含 'X' 和 'X (主要)'
        df_girders_filtered = df_girders[df_girders['走向'].str.startswith('X', na=False)].copy()
    elif direction.upper() == 'Y':
        # 包含 'Y' 和 'Y (主要)'
        df_girders_filtered = df_girders[df_girders['走向'].str.startswith('Y', na=False)].copy()
    else:
        print(f"❌ 錯誤：未知的方向 '{direction}'。")
        return None
        
    print(f"   ... 從 {len(df_girders)} 根大梁中，篩選出 {len(df_girders_filtered)} 根 {direction} 向的梁。")
    # ‼️‼️‼️ V5 篩選結束 ‼️‼️‼️

    # 如果該方向沒有梁，回傳一個空的 DataFrame，
    # 這將導致所有柱的 Ratio 都被 .fillna(1.0) 補上
    if df_girders_filtered.empty:
        print(f"   [警告] 找不到任何 {direction} 向的梁，所有 Ratio 將設為 1.0。")
        return pd.DataFrame(columns=['SumMp', 'Mbe_abs', 'Ratio']) 
        
    # --- 建立節點資料庫 (僅使用已篩選的梁) ---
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
    
    # 處理特殊情況
    df_joints_sum['Ratio'] = df_joints_sum['Ratio'].replace([np.inf, -np.inf], 1.0)
    df_joints_sum['Ratio'] = df_joints_sum['Ratio'].fillna(1.0)
    
    print(f"   ... 成功計算 {len(df_joints_sum)} 個 {direction} 向節點的比值。")
    return df_joints_sum


def calculate_column_vp(df_cols, df_joint_ratios, combo_name, direction):
    """
    (Vp 邏輯 步驟 1, 3, 4 - V3 修正版)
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
    
    # 3. ‼️ V3 修正: 合併整個 df_joint_ratios (包含 SumMp 和 Mbe_abs)
    
    # 合併柱底 (i-end)
    df_cols = df_cols.merge(df_joint_ratios, left_on=joint_bot_col, right_index=True, how='left')
    df_cols = df_cols.rename(columns={'Ratio': 'Ratio_bot', 'SumMp': 'SumMp_bot', 'Mbe_abs': 'SumMbe_bot'})
    
    # 合併柱頂 (j-end)
    df_cols = df_cols.merge(df_joint_ratios, left_on=joint_top_col, right_index=True, how='left')
    df_cols = df_cols.rename(columns={'Ratio': 'Ratio_top', 'SumMp': 'SumMp_top', 'Mbe_abs': 'SumMbe_top'})
    
    # 4. 處理懸臂柱 (Ratio = NaN)
    df_cols['Ratio_bot'] = df_cols['Ratio_bot'].fillna(1.0)
    df_cols['Ratio_top'] = df_cols['Ratio_top'].fillna(1.0)
    # 處理查核欄位的 NaN (設為 0)
    df_cols = df_cols.fillna({
        'SumMp_bot': 0, 'SumMbe_bot': 0,
        'SumMp_top': 0, 'SumMbe_top': 0
    })

    # 5. 步驟 1 & 2: 計算 Mcp (柱塑性彎矩)
    # Mcp = |Mce| * Ratio
    # ‼️ V3 修正: 儲存 Mce 絕對值供查核
    df_cols['Mce_bot_abs'] = df_cols[mce_bot_col].abs()
    df_cols['Mce_top_abs'] = df_cols[mce_top_col].abs()
    
    df_cols['Mcp_bot'] = df_cols['Mce_bot_abs'] * df_cols['Ratio_bot']
    df_cols['Mcp_top'] = df_cols['Mce_top_abs'] * df_cols['Ratio_top']
    
    # 6. 步驟 3: 計算單支柱的 Vp
    # Vp = (|Mcp_top| + |Mcp_bot|) / L_n
    df_cols['Vp (ton-f)'] = (df_cols['Mcp_bot'] + df_cols['Mcp_top']) / df_cols['柱長 (m)']
    
    df_cols['Vp (ton-f)'] = df_cols['Vp (ton-f)'].replace([np.inf, -np.inf], 0).fillna(0)
    
    print("   ... 成功計算所有柱的 Vp。")
    return df_cols

# 
# ‼️ V3 新增函式 (V5 修正標題)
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
    print(f"  柱淨高 (Ln):   {example_col['柱長 (m)']:.3f} m")

    # ‼️ V5 修正: 更新公式標題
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

    print("\n--- [ 4. 柱 Vp 計算 (Vp = (Mcp_bot + Mcp_top) / Ln) ] ---")
    print(f"  Vp = ({example_col['Mcp_bot']:.2f} + {example_col['Mcp_top']:.2f}) / {example_col['柱長 (m)']:.3f}")
    print(f"  Vp = {example_col['Vp (ton-f)']:.2f} tf")
    print("="*40)

# -----------------------------------------------------------

def main():
    """主執行函式"""
    
    # 步驟 1: 載入資料
    df_cols, df_girders = load_data(COLUMN_CSV_FILE, GIRDER_CSV_FILE)
    if df_cols is None:
        return

    # 步驟 2: 計算節點比值 (‼️ V5 修正: 傳入 DIRECTION_TO_CALCULATE)
    df_joint_ratios_full = calculate_joint_ratios(df_girders, USER_LOAD_COMBO, DIRECTION_TO_CALCULATE)
    if df_joint_ratios_full is None:
        return
        
    # 步驟 3: 計算柱 Vp
    df_cols_vp = calculate_column_vp(df_cols, df_joint_ratios_full, USER_LOAD_COMBO, DIRECTION_TO_CALCULATE)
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
        # 嘗試提取樓層名稱中的數字 (例如 'RF', '10F' -> 10, '1F' -> 1)
        # 增加對 'R' (RF) 和 'G' (GL) 的特殊處理
        df_story_shear['SortKey'] = df_story_shear['樓層'].str.upper()
        df_story_shear['SortKey'] = df_story_shear['SortKey'].replace(r'[R]', '999', regex=True)
        df_story_shear['SortKey'] = df_story_shear['SortKey'].str.extract(r'(\d+\.?\d*)').astype(float)
        df_story_shear = df_story_shear.sort_values(by='SortKey', ascending=False)
    except:
        # 如果失敗，按字母順序排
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
        # V3 修正: 增加查核欄位到輸出
        final_columns = [
            '樓層', '柱編號 (Name)', '柱斷面', '柱長 (m)', 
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