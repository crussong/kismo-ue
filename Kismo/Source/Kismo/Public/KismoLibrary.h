#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "KismoLibrary.generated.h"

class UBlueprint;
class UWidgetBlueprint;

/** Editor helpers for writing Blueprints from scripts. Callable from editor Python as unreal.KismoLibrary. */
UCLASS()
class UKismoLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** Names of all graphs of a Blueprint (event graphs and functions). */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static TArray<FString> ListGraphs(UBlueprint* Blueprint);

	/** Like Ctrl+A, Del, Ctrl+V in the graph GraphName: removes every node, then imports the copy/paste text.
	 *  Returns the number of imported nodes. Compare it with the number of 'Begin Object' blocks in the text: the editor
	 *  silently drops nodes it refuses (e.g. calls to BlueprintInternalUseOnly functions). OutRemoved = nodes removed first,
	 *  OutImported = names of the imported nodes. Returns -1 if the graph does not exist. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 ReplaceGraphNodes(UBlueprint* Blueprint, FName GraphName, const FString& Text, int32& OutRemoved, TArray<FString>& OutImported);

	/** Like Ctrl+A, Ctrl+C in the graph GraphName: writes every node as copy/paste text (the format ReplaceGraphNodes
	 *  takes). Returns the number of exported nodes, or -1 if the graph does not exist. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 ExportGraphNodes(UBlueprint* Blueprint, FName GraphName, FString& OutText);

	/** Like selecting the root widget and Ctrl+C in the widget designer: writes the whole widget tree as copy/paste
	 *  text (the format ReplaceWidgetTree takes). Returns the number of exported widgets, 0 for an empty tree. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 ExportWidgetTree(UWidgetBlueprint* Blueprint, FString& OutText);

	/** Like Ctrl+A, Del, Ctrl+V in the widget designer: removes the whole widget tree, then imports the copy/paste text as
	 *  the new tree (one root widget, or a canvas panel around several roots). Returns the number of imported widgets. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 ReplaceWidgetTree(UWidgetBlueprint* Blueprint, const FString& Text);

	/** Overrides the parent function OverrideName (e.g. OnMouseButtonDown of UserWidget) with a graph that calls the custom
	 *  event EventName of the same Blueprint, passing every parameter with the same name, and returns the default value.
	 *  The custom event must exist and be compiled. Replaces an existing override graph. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString AddOverrideForwarder(UBlueprint* Blueprint, FName OverrideName, FName EventName);

	/** Adds a member variable (like the + in My Blueprint) with a basic pin category such as "int", "bool", "string",
	 *  "name", "text" or "real" (sub category "double" or "float"). Returns false if it exists or the category is empty. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static bool AddMemberVariable(UBlueprint* Blueprint, FName Name, FName PinCategory, FName PinSubCategory);

	/** Like AddMemberVariable, but as an array (e.g. "string" -> TArray<FString>). */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static bool AddArrayMemberVariable(UBlueprint* Blueprint, FName Name, FName PinCategory, FName PinSubCategory);

	/** Adds an object-reference member variable whose type is the class at ClassPath (e.g. "/Script/Engine.Actor").
	 *  Returns false if it exists or the class cannot be loaded. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static bool AddObjectMemberVariable(UBlueprint* Blueprint, FName Name, const FString& ClassPath);

	/** Adds a struct member variable (StructPath e.g. "/Script/CoreUObject.Vector"), as an array if bArray.
	 *  Returns false if it exists or the struct cannot be loaded. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static bool AddStructMemberVariable(UBlueprint* Blueprint, FName Name, const FString& StructPath, bool bArray);

	/** Compiles and returns every compiler message as "Error: ...", "Warning: ..." or "Note: ...",
	 *  followed by a "Status: N errors, M warnings" line. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static TArray<FString> CompileWithLog(UBlueprint* Blueprint);
};
